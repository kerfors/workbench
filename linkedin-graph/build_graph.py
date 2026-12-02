"""Build a local RDF knowledge graph (Turtle) from a LinkedIn data export.

Usage:
    python build_graph.py <export_folder> <output_folder>

One Turtle file per CSV in <output_folder>/graph/, named after the CSV.
Identifiers are relative IRIs scoped to the file that mints them,
e.g. <Positions.ttl#position-1>, <Connections.ttl#in-dean-allemang-96218>.
A person or organisation seen in several files is minted once (first file
in BUILD_ORDER that sees it) and referenced from the other files.

Also written:
    graph/vocab.ttl   local terms where schema.org has no fitting property
    graph/index.ttl   VoID description of the collection (one subset per file)
    graph/all.trig    all files as named graphs, for loading into a store
    index.html        overview; every figure comes from a SPARQL query

Fails fast on CSV files without a mapping and on unknown date formats.
"""

import html
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote

import pandas as pd
from rdflib import BNode, Dataset, Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, FOAF, RDF, RDFS, VOID, XSD

SCHEMA = Namespace("https://schema.org/")
BASE = "file:///linkedin-kg/graph/"   # internal only; stripped on output
LIX = Namespace(BASE + "vocab.ttl#")
LI_IN = "https://www.linkedin.com/in/"

# Order matters: the first file that sees a person/organisation mints it.
BUILD_ORDER = [
    "Profile.csv",
    "Profile Summary.csv",
    "Positions.csv",
    "Education.csv",
    "Publications.csv",
    "Projects.csv",
    "Certifications.csv",
    "Skills.csv",
    "Company Follows.csv",
    "Connections.csv",
    "Endorsement_Received_Info.csv",
    "Endorsement_Given_Info.csv",
    "messages.csv",
    "guide_messages.csv",
    "Rich_Media.csv",
    "Email Addresses.csv",
    "PhoneNumbers.csv",
    "Whatsapp Phone Numbers.csv",
    "Registration.csv",
    "Articles",
    "Shares.csv",
    "InstantReposts.csv",
    "Comments.csv",
    "Reactions.csv",
    "Votes.csv",
    "Saved_Items.csv",
    "Invitations.csv",
    "Events.csv",
    "Recommendations_Received.csv",
    "Recommendations_Given.csv",
    "Member_Follows.csv",
    "Hashtag_Follows.csv",
    "Notes.csv",
]

# Present in the complete export, deliberately not mapped (decision 2026-11-26:
# own content + network only; LinkedIn's profiling, ads, logins and learning stay as CSV).
SKIPPED = {
    "Ad_Targeting.csv",
    "Ads Clicked.csv",
    "Inferences_about_you.csv",
    "Inferred Credibility Scores.csv",
    "LAN Ads Engagement.csv",
    "Learning.csv",
    "LearningCoachMessages.csv",
    "learning_coach_messages.csv",
    "learning_role_play_messages.csv",
    "Logins.csv",
    "Receipts_v2.csv",
    "SavedJobAlerts.csv",
    "SearchQueries.csv",
    "Security Challenges.csv",
    "Verifications.csv",
}

VOCAB = {
    "headline": ("LinkedIn headline", "The headline line shown under the member's name.", SCHEMA.disambiguatingDescription),
    "industry": ("industry", "Industry as selected on the LinkedIn profile.", None),
    "twitterHandle": ("Twitter handle", "Twitter handle as listed on the LinkedIn profile.", None),
    "connectedOn": ("connected on", "Date the LinkedIn connection with the export owner was made. Stated on the connected person.", None),
    "endorsementStatus": ("endorsement status", "Status of a LinkedIn skill endorsement as exported (e.g. ACCEPTED).", None),
    "folder": ("message folder", "LinkedIn messaging folder of the message (e.g. INBOX, ARCHIVE).", None),
    "isDraft": ("is draft", "Whether the message is an unsent draft.", None),
    "uploadKind": ("upload kind", "Kind of upload as worded in the export (e.g. feed photo, video).", None),
    "uploadedBy": ("uploaded by", "Member who uploaded the media item.", None),
    "startedOn": ("started on", "Start date as given in the export, where schema.org has no fitting property for the class.", None),
    "confirmed": ("confirmed", "Whether LinkedIn reports the contact point as confirmed.", None),
    "primary": ("primary", "Whether LinkedIn reports the contact point as primary.", None),
    "isWhatsAppNumber": ("is WhatsApp number", "Value of Is_WhatsApp_Number in the export.", None),
    "registeredAt": ("registered at", "Time the LinkedIn account was registered.", None),
    "registrationIp": ("registration IP", "IP address recorded at LinkedIn registration.", None),
    "sourceFile": ("source file", "CSV file in the LinkedIn export a graph file was generated from.", None),
    "sourceRows": ("source rows", "Number of data rows in the source CSV file.", None),
    "reactionType": ("reaction type", "LinkedIn reaction type as exported (e.g. LIKE, PRAISE, INTEREST).", None),
    "recommendationStatus": ("recommendation status", "Status of a LinkedIn recommendation as exported (e.g. VISIBLE).", None),
    "invitationDirection": ("invitation direction", "Direction of a connection invitation as exported (INCOMING/OUTGOING).", None),
    "rsvpStatus": ("RSVP status", "Event status as exported (e.g. RELINQUISHED).", None),
    "followStatus": ("follow status", "Follow status as exported (e.g. Active, Follow).", None),
    "lastModified": ("last modified", "Last-modified time as exported, on an action.", None),
    "nameMatch": ("name match", "Person known only by display name has exactly the same display name as exactly one person identified by a LinkedIn profile URL in this export. A string match, not verified identity.", None),
    "notMapped": ("not mapped", "Export file present but deliberately not mapped to RDF.", None),
}

VOCAB_CLASSES = {
    "ConnectionInvitation": ("connection invitation", "A LinkedIn invitation to connect, sent or received.", SCHEMA.CommunicateAction),
}


# ---------------------------------------------------------------- helpers

def slugify(text):
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", norm.lower()).strip("-")
    return slug or "x"


def li_slug(url):
    m = re.search(r"linkedin\.com/in/([^/?#]+)", url)
    if not m:
        raise ValueError(f"Not a LinkedIn /in/ profile URL: {url!r}")
    slug = quote(unquote(m.group(1)), safe="-_.~")
    if not re.fullmatch(r"[A-Za-z0-9\-_.~%]+", slug):
        raise ValueError(f"Unexpected characters in LinkedIn slug: {slug!r}")
    return slug


DATE_FORMATS = [
    (r"^\d{4}$", None, XSD.gYear),
    (None, "%b %Y", XSD.gYearMonth),
    (None, "%b %d, %Y", XSD.date),
    (None, "%d %b %Y", XSD.date),
    (None, "%Y/%m/%d %H:%M:%S UTC", XSD.dateTime),
    (None, "%Y-%m-%d %H:%M:%S UTC", XSD.dateTime),
    (None, "%a %b %d %H:%M:%S GMT %Y", XSD.dateTime),
    (None, "%B %d, %Y at %I:%M %p (GMT)", XSD.dateTime),
    (None, "%m/%d/%y, %I:%M %p", "local-dateTime"),
    (None, "%Y-%m-%d %H:%M:%S", "local-dateTime"),
    (None, "%Y-%m-%d %H:%M", "local-dateTime"),
    (None, "%b %d, %Y %I:%M %p", "local-dateTime"),
]


def date_lit(text):
    s = text.strip()
    for regex, fmt, dtype in DATE_FORMATS:
        if regex:
            if re.fullmatch(regex, s):
                return Literal(s, datatype=dtype)
            continue
        try:
            d = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if dtype == XSD.gYearMonth:
            return Literal(d.strftime("%Y-%m"), datatype=XSD.gYearMonth)
        if dtype == XSD.date:
            return Literal(d.strftime("%Y-%m-%d"), datatype=XSD.date)
        if dtype == XSD.dateTime:
            return Literal(d.strftime("%Y-%m-%dT%H:%M:%SZ"), datatype=XSD.dateTime)
        if dtype == "local-dateTime":
            return Literal(d.strftime("%Y-%m-%dT%H:%M:%S"), datatype=XSD.dateTime)
    raise ValueError(f"Unknown date format: {text!r}")


def read_csv(path):
    raw = path.read_text(encoding="utf-8")
    skip = 0
    if raw.startswith("Notes:"):
        lines = raw.splitlines()
        hits = [i for i, line in enumerate(lines) if line.startswith("First Name,")]
        if not hits:
            raise ValueError(f"{path.name}: notes block without 'First Name,' header")
        skip = hits[0]
    return pd.read_csv(path, skiprows=skip, dtype=str, keep_default_na=False)


def read_comments(path):
    """Comments.csv is not valid CSV: multi-line messages with unescaped quotes.
    A record starts at a line beginning with 'YYYY-MM-DD HH:MM:SS,<link>,'."""
    raw = path.read_text(encoding="utf-8")
    header, body = raw.split("\n", 1)
    if header.strip() != "Date,Link,Message":
        raise ValueError(f"Comments.csv: unexpected header {header!r}")
    start = r"^(?=\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,)"
    records = [r for r in re.split(start, body, flags=re.M) if r.strip()]
    rows = []
    for rec in records:
        m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),(\S*?),(.*)\Z", rec.rstrip("\n"), re.S)
        if not m:
            raise ValueError(f"Comments.csv: unparsable record {rec[:120]!r}")
        date, link, msg = m.groups()
        if msg.startswith('"') and msg.endswith('"') and len(msg) >= 2:
            msg = msg[1:-1].replace('""', '"')
        msg = msg.replace('\\"', '"')  # LinkedIn escapes inner quotes as \" in this file
        rows.append({"Date": date, "Link": link, "Message": msg})
    return pd.DataFrame(rows, columns=["Date", "Link", "Message"])


def read_articles(folder):
    """One row per exported article HTML file."""
    rows = []
    for f in sorted(folder.glob("*.html")):
        text = f.read_text(encoding="utf-8")
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", text, re.S)
        if not h1:
            raise ValueError(f"Article without <h1>: {f.name}")
        link = re.search(r'<a href="([^"]+)"', h1.group(1))
        title = html.unescape(re.sub(r"<[^>]+>", "", h1.group(1))).strip()
        created = re.search(r'<p class="created">Created on ([^<]+)</p>', text)
        published = re.search(r'<p class="published">Published on ([^<]+)</p>', text)
        if not created or not published:
            raise ValueError(f"Article without created/published line: {f.name}")
        body = text[published.end():]
        body = re.sub(r"</(p|h1|h2|h3|li|blockquote|div)>", "\n\n", body)
        body = re.sub(r"<br\s*/?>", "\n", body)
        body = html.unescape(re.sub(r"<[^>]+>", "", body))
        body = re.sub(r"\n{3,}", "\n\n", body).strip()
        pub = published.group(1).strip()
        rows.append({
            "File": f.name,
            "Title": title,
            "Url": link.group(1) if link else "",
            "Created": created.group(1).strip(),
            "Published": "" if pub == "---" else pub,
            "Body": body,
        })
    return pd.DataFrame(rows, columns=["File", "Title", "Url", "Created", "Published", "Body"])


def post_urn(url):
    m = re.search(r"(urn:li:[A-Za-z]+:[^/?#\s]+)", unquote(url))
    return m.group(1).rstrip("/") if m else None


def v(row, col):
    return row[col].strip()


class Registry:
    """Shared identity for persons and organisations across files."""

    def __init__(self):
        self.persons = {}   # linkedin slug -> IRI
        self.orgs = {}      # exact name -> IRI
        self.skills = {}    # exact name -> IRI
        self.posts = {}     # urn:li:<type>:<id> -> IRI
        self.articles = {}  # article URL -> IRI
        self.named = {}     # (file stem, name) -> IRI, for persons known by name only
        self.url_person_names = {}  # display name -> set of URL-identified person IRIs
        self.fragments = {} # file stem -> set of used fragments
        self.me = URIRef(BASE + "Profile.ttl#me")
        self.self_slug = None

    def mint(self, stem, frag):
        used = self.fragments.setdefault(stem, set())
        base, n = frag, 2
        while frag in used:
            frag = f"{base}-{n}"
            n += 1
        used.add(frag)
        return URIRef(f"{BASE}{stem}.ttl#{frag}")


class FileGraph:
    def __init__(self, stem, reg):
        self.stem = stem
        self.reg = reg
        self.g = Graph()
        self.g.bind("schema", SCHEMA)
        self.g.bind("lix", LIX)
        self.g.bind("foaf", FOAF)

    def add(self, s, p, o):
        self.g.add((s, p, o))

    def lit(self, s, p, text, **kw):
        if text:
            self.g.add((s, p, Literal(text, **kw)))

    def date(self, s, p, text):
        if text:
            self.g.add((s, p, date_lit(text)))

    def iri(self, frag):
        return self.reg.mint(self.stem, frag)

    def person(self, url, given="", family="", name=""):
        slug = li_slug(url)
        if slug == self.reg.self_slug:
            return self.reg.me
        if slug in self.reg.persons:
            return self.reg.persons[slug]
        p = self.iri("in-" + slug)
        self.reg.persons[slug] = p
        self.add(p, RDF.type, SCHEMA.Person)
        self.add(p, SCHEMA.sameAs, URIRef(LI_IN + slug))
        self.lit(p, SCHEMA.givenName, given)
        self.lit(p, SCHEMA.familyName, family)
        full = name or " ".join(x for x in (given, family) if x)
        self.lit(p, SCHEMA.name, full)
        if full:
            self.reg.url_person_names.setdefault(full, set()).add(p)
        return p

    def named_person(self, name):
        """Person known only by display name: scoped to this file, never merged across files."""
        key = (self.stem, name)
        if key not in self.reg.named:
            p = self.iri("person-" + slugify(name))
            self.reg.named[key] = p
            self.add(p, RDF.type, SCHEMA.Person)
            self.add(p, SCHEMA.name, Literal(name))
            matches = self.reg.url_person_names.get(name, set())
            if len(matches) == 1:
                self.add(p, LIX.nameMatch, next(iter(matches)))
        return self.reg.named[key]

    def post(self, url):
        """A LinkedIn post or article referenced by URL, identified by its urn:li:<type>:<id>."""
        urn = post_urn(url)
        if urn is None:
            return URIRef(url)
        if urn in self.reg.posts:
            return self.reg.posts[urn]
        _, _, kind, ident = urn.split(":", 3)
        p = self.iri(f"{kind}-{slugify(ident)}")
        self.reg.posts[urn] = p
        if kind in ("article", "articleSegment"):
            cls = SCHEMA.Article
        elif kind == "treasurymedia":
            cls = SCHEMA.MediaObject
        else:
            cls = SCHEMA.SocialMediaPosting
        self.add(p, RDF.type, cls)
        self.add(p, SCHEMA.identifier, Literal(urn))
        self.add(p, SCHEMA.url, URIRef("https://www.linkedin.com/feed/update/" + urn))
        return p

    def org(self, name, cls=SCHEMA.Organization):
        if name in self.reg.orgs:
            return self.reg.orgs[name]
        o = self.iri("org-" + slugify(name))
        self.reg.orgs[name] = o
        self.add(o, RDF.type, cls)
        self.add(o, SCHEMA.name, Literal(name))
        return o

    def skill(self, name):
        if name in self.reg.skills:
            return self.reg.skills[name]
        t = self.iri("skill-" + slugify(name))
        self.reg.skills[name] = t
        self.add(t, RDF.type, SCHEMA.DefinedTerm)
        self.add(t, SCHEMA.name, Literal(name))
        return t


# ---------------------------------------------------------------- mappings

def map_profile(df, fg):
    if len(df) != 1:
        raise ValueError(f"Profile.csv: expected 1 row, got {len(df)}")
    r = df.iloc[0]
    me = fg.reg.me
    fg.reg.fragments.setdefault(fg.stem, set()).add("me")
    fg.add(me, RDF.type, SCHEMA.Person)
    fg.add(me, RDF.type, FOAF.Person)
    fg.lit(me, SCHEMA.givenName, v(r, "First Name"))
    fg.lit(me, SCHEMA.familyName, v(r, "Last Name"))
    fg.lit(me, SCHEMA.name, f"{v(r, 'First Name')} {v(r, 'Last Name')}".strip())
    fg.lit(me, SCHEMA.birthDate, v(r, "Birth Date"))
    fg.lit(me, LIX.headline, v(r, "Headline"))
    fg.lit(me, SCHEMA.description, v(r, "Summary"))
    fg.lit(me, LIX.industry, v(r, "Industry"))
    if v(r, "Zip Code") or v(r, "Address"):
        a = fg.iri("address")
        fg.add(me, SCHEMA.address, a)
        fg.add(a, RDF.type, SCHEMA.PostalAddress)
        fg.lit(a, SCHEMA.postalCode, v(r, "Zip Code"))
        fg.lit(a, SCHEMA.streetAddress, v(r, "Address"))
    if v(r, "Geo Location"):
        place = fg.iri("home-location")
        fg.add(me, SCHEMA.homeLocation, place)
        fg.add(place, RDF.type, SCHEMA.Place)
        fg.lit(place, SCHEMA.name, v(r, "Geo Location"))
    for handle in re.findall(r"[^\[\],\s]+", v(r, "Twitter Handles")):
        fg.lit(me, LIX.twitterHandle, handle)
    for _kind, url in re.findall(r"([A-Z_]+):(https?://[^,\]]+)", v(r, "Websites")):
        fg.add(me, SCHEMA.url, URIRef(url.strip()))
    if v(r, "Instant Messengers") or v(r, "Maiden Name"):
        raise ValueError("Profile.csv: Instant Messengers / Maiden Name now populated; add a mapping")


def map_profile_summary(df, fg):
    for _, r in df.iterrows():
        fg.lit(fg.reg.me, SCHEMA.abstract, v(r, "Profile Summary"))


def map_positions(df, fg):
    for i, r in df.iterrows():
        role = fg.iri(f"position-{i + 1}")
        org = fg.org(v(r, "Company Name"))
        link = SCHEMA.alumniOf if v(r, "Finished On") else SCHEMA.worksFor
        fg.add(fg.reg.me, link, role)
        fg.add(role, RDF.type, SCHEMA.EmployeeRole)
        fg.add(role, link, org)
        fg.lit(role, SCHEMA.roleName, v(r, "Title"))
        fg.lit(role, SCHEMA.description, v(r, "Description"))
        fg.lit(role, SCHEMA.location, v(r, "Location"))
        fg.date(role, SCHEMA.startDate, v(r, "Started On"))
        fg.date(role, SCHEMA.endDate, v(r, "Finished On"))


def map_education(df, fg):
    for i, r in df.iterrows():
        role = fg.iri(f"education-{i + 1}")
        org = fg.org(v(r, "School Name"), SCHEMA.EducationalOrganization)
        fg.add(fg.reg.me, SCHEMA.alumniOf, role)
        fg.add(role, RDF.type, SCHEMA.OrganizationRole)
        fg.add(role, SCHEMA.alumniOf, org)
        fg.lit(role, SCHEMA.roleName, v(r, "Degree Name"))
        fg.lit(role, SCHEMA.description, v(r, "Notes"))
        fg.lit(role, SCHEMA.disambiguatingDescription, v(r, "Activities"))
        fg.date(role, SCHEMA.startDate, v(r, "Start Date"))
        fg.date(role, SCHEMA.endDate, v(r, "End Date"))


def map_publications(df, fg):
    for i, r in df.iterrows():
        w = fg.iri(f"publication-{i + 1}")
        fg.add(w, RDF.type, SCHEMA.CreativeWork)
        fg.add(w, SCHEMA.author, fg.reg.me)
        fg.lit(w, SCHEMA.name, v(r, "Name"))
        fg.date(w, SCHEMA.datePublished, v(r, "Published On"))
        fg.lit(w, SCHEMA.description, v(r, "Description"))
        if v(r, "Publisher"):
            fg.add(w, SCHEMA.publisher, fg.org(v(r, "Publisher")))
        if v(r, "Url"):
            fg.add(w, SCHEMA.url, URIRef(v(r, "Url")))


def map_projects(df, fg):
    for i, r in df.iterrows():
        p = fg.iri(f"project-{i + 1}")
        fg.add(p, RDF.type, SCHEMA.Project)
        fg.add(fg.reg.me, SCHEMA.memberOf, p)
        fg.lit(p, SCHEMA.name, v(r, "Title"))
        fg.lit(p, SCHEMA.description, v(r, "Description"))
        if v(r, "Url"):
            fg.add(p, SCHEMA.url, URIRef(v(r, "Url")))
        fg.date(p, SCHEMA.startDate, v(r, "Started On"))
        fg.date(p, SCHEMA.endDate, v(r, "Finished On"))


def map_certifications(df, fg):
    for i, r in df.iterrows():
        c = fg.iri(f"certification-{i + 1}")
        fg.add(c, RDF.type, SCHEMA.EducationalOccupationalCredential)
        fg.add(fg.reg.me, SCHEMA.hasCredential, c)
        fg.lit(c, SCHEMA.name, v(r, "Name"))
        if v(r, "Url"):
            fg.add(c, SCHEMA.url, URIRef(v(r, "Url")))
        if v(r, "Authority"):
            fg.add(c, SCHEMA.recognizedBy, fg.org(v(r, "Authority")))
        fg.date(c, LIX.startedOn, v(r, "Started On"))
        fg.date(c, SCHEMA.validUntil, v(r, "Finished On"))
        fg.lit(c, SCHEMA.identifier, v(r, "License Number"))


def map_skills(df, fg):
    ts = fg.iri("skill-terms")
    fg.add(ts, RDF.type, SCHEMA.DefinedTermSet)
    fg.add(ts, SCHEMA.name, Literal("LinkedIn skill terms in this export"))
    for _, r in df.iterrows():
        t = fg.skill(v(r, "Name"))
        fg.add(fg.reg.me, SCHEMA.knowsAbout, t)
    for t in fg.reg.skills.values():
        fg.add(t, SCHEMA.inDefinedTermSet, ts)


def map_company_follows(df, fg):
    for i, r in df.iterrows():
        a = fg.iri(f"follow-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.FollowAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, fg.org(v(r, "Organization")))
        fg.date(a, SCHEMA.startTime, v(r, "Followed On"))


def map_connections(df, fg):
    hidden = 0
    for _, r in df.iterrows():
        if v(r, "URL"):
            p = fg.person(v(r, "URL"), v(r, "First Name"), v(r, "Last Name"))
        else:
            hidden += 1
            p = fg.iri(f"hidden-{hidden}")
            fg.add(p, RDF.type, SCHEMA.Person)
        fg.add(fg.reg.me, SCHEMA.knows, p)
        fg.lit(p, SCHEMA.email, v(r, "Email Address"))
        fg.lit(p, SCHEMA.jobTitle, v(r, "Position"))
        if v(r, "Company"):
            fg.add(p, SCHEMA.worksFor, fg.org(v(r, "Company")))
        fg.date(p, LIX.connectedOn, v(r, "Connected On"))


def map_endorsements(df, fg, direction):
    other = "Endorser" if direction == "received" else "Endorsee"
    for i, r in df.iterrows():
        p = fg.person(v(r, f"{other} Public Url"), v(r, f"{other} First Name"), v(r, f"{other} Last Name"))
        a = fg.iri(f"endorsement-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.EndorseAction)
        agent, endorsee = (p, fg.reg.me) if direction == "received" else (fg.reg.me, p)
        fg.add(a, SCHEMA.agent, agent)
        fg.add(a, SCHEMA.endorsee, endorsee)
        fg.add(a, SCHEMA.object, fg.skill(v(r, "Skill Name")))
        fg.date(a, SCHEMA.startTime, v(r, "Endorsement Date"))
        fg.lit(a, LIX.endorsementStatus, v(r, "Endorsement Status"))


def derive_self_slug(df, profile_name, reg):
    urls = set(df.loc[df["FROM"].str.strip() == profile_name, "SENDER PROFILE URL"].str.strip()) - {""}
    if len(urls) != 1:
        raise ValueError(f"messages: expected one profile URL for {profile_name!r}, found {sorted(urls)}")
    reg.self_slug = li_slug(urls.pop())


def map_messages(df, fg):
    named = {}

    def agent(url, name):
        if url:
            return fg.person(url, name=name)
        if not name:
            raise ValueError("messages: participant without URL and name")
        if name not in named:
            a = fg.iri("agent-" + slugify(name))
            fg.add(a, RDF.type, FOAF.Agent)
            fg.add(a, SCHEMA.name, Literal(name))
            named[name] = a
        return named[name]

    if fg.reg.self_slug and len(df):
        fg.add(fg.reg.me, SCHEMA.sameAs, URIRef(LI_IN + fg.reg.self_slug))
    convs = {}
    for i, r in df.iterrows():
        cid = v(r, "CONVERSATION ID")
        if cid not in convs:
            c = fg.iri(f"conversation-{len(convs) + 1}")
            convs[cid] = c
            fg.add(c, RDF.type, SCHEMA.Conversation)
            fg.add(c, SCHEMA.identifier, Literal(cid))
        c = convs[cid]
        fg.lit(c, SCHEMA.name, v(r, "CONVERSATION TITLE"))
        m = fg.iri(f"message-{i + 1}")
        fg.add(m, RDF.type, SCHEMA.Message)
        fg.add(m, SCHEMA.isPartOf, c)
        fg.add(m, SCHEMA.sender, agent(v(r, "SENDER PROFILE URL"), v(r, "FROM")))
        urls = [u.strip() for u in v(r, "RECIPIENT PROFILE URLS").split(",") if u.strip()]
        names = [n.strip() for n in v(r, "TO").split(",") if n.strip()]
        if urls:
            paired = names if len(names) == len(urls) else [""] * len(urls)
            for u, n in zip(urls, paired):
                fg.add(m, SCHEMA.recipient, agent(u, n))
        else:
            for n in names:
                fg.add(m, SCHEMA.recipient, agent("", n))
        fg.date(m, SCHEMA.dateSent, v(r, "DATE"))
        fg.lit(m, SCHEMA.headline, v(r, "SUBJECT"))
        fg.lit(m, SCHEMA.text, v(r, "CONTENT"))
        fg.lit(m, LIX.folder, v(r, "FOLDER"))
        if "IS MESSAGE DRAFT" in df.columns:
            draft = v(r, "IS MESSAGE DRAFT")
            if draft not in ("Yes", "No"):
                raise ValueError(f"messages: unexpected IS MESSAGE DRAFT {draft!r}")
            fg.add(m, LIX.isDraft, Literal(draft == "Yes"))
        if "ATTACHMENTS" in df.columns:
            for att in re.split(r"[,\s]+(?=https?://)", v(r, "ATTACHMENTS")):
                if att.strip():
                    fg.add(m, SCHEMA.messageAttachment, URIRef(att.strip()))


def map_rich_media(df, fg):
    for i, r in df.iterrows():
        m = re.fullmatch(r"You uploaded an? (.+?) on (.+)", v(r, "Date/Time"))
        if not m:
            raise ValueError(f"Rich_Media: unexpected Date/Time {v(r, 'Date/Time')!r}")
        kind, when = m.groups()
        if "video" in kind:
            cls = SCHEMA.VideoObject
        elif "photo" in kind:
            cls = SCHEMA.ImageObject
        else:
            raise ValueError(f"Rich_Media: unknown kind {kind!r}")
        o = fg.iri(f"media-{i + 1}")
        fg.add(o, RDF.type, cls)
        fg.add(o, LIX.uploadedBy, fg.reg.me)
        fg.lit(o, LIX.uploadKind, kind)
        fg.date(o, SCHEMA.uploadDate, when)
        fg.lit(o, SCHEMA.description, v(r, "Media Description"))
        if v(r, "Media Link"):
            fg.add(o, SCHEMA.contentUrl, URIRef(v(r, "Media Link")))


def yes_no(text, where):
    if text not in ("Yes", "No"):
        raise ValueError(f"{where}: expected Yes/No, got {text!r}")
    return Literal(text == "Yes")


def map_emails(df, fg):
    for i, r in df.iterrows():
        cp = fg.iri(f"email-{i + 1}")
        fg.add(fg.reg.me, SCHEMA.contactPoint, cp)
        fg.add(cp, RDF.type, SCHEMA.ContactPoint)
        fg.lit(cp, SCHEMA.email, v(r, "Email Address"))
        fg.add(cp, LIX.confirmed, yes_no(v(r, "Confirmed"), "Email Addresses"))
        fg.add(cp, LIX.primary, yes_no(v(r, "Primary"), "Email Addresses"))
        if v(r, "Updated On") != "Not Available":
            fg.date(cp, SCHEMA.dateModified, v(r, "Updated On"))


def map_phones(df, fg):
    n = 0
    for _, r in df.iterrows():
        if not v(r, "Number"):
            continue
        n += 1
        cp = fg.iri(f"phone-{n}")
        fg.add(fg.reg.me, SCHEMA.contactPoint, cp)
        fg.add(cp, RDF.type, SCHEMA.ContactPoint)
        fg.lit(cp, SCHEMA.telephone, v(r, "Number"))
        fg.lit(cp, SCHEMA.contactType, v(r, "Type"))
        fg.lit(cp, SCHEMA.identifier, v(r, "Extension"))


def map_whatsapp(df, fg):
    for i, r in df.iterrows():
        cp = fg.iri(f"whatsapp-{i + 1}")
        fg.add(fg.reg.me, SCHEMA.contactPoint, cp)
        fg.add(cp, RDF.type, SCHEMA.ContactPoint)
        fg.lit(cp, SCHEMA.telephone, v(r, "Number"))
        fg.lit(cp, SCHEMA.identifier, v(r, "Extension"))
        flag = v(r, "Is_WhatsApp_Number")
        if flag not in ("true", "false"):
            raise ValueError(f"Whatsapp: unexpected Is_WhatsApp_Number {flag!r}")
        fg.add(cp, LIX.isWhatsAppNumber, Literal(flag == "true"))


def map_registration(df, fg):
    for _, r in df.iterrows():
        fg.date(fg.reg.me, LIX.registeredAt, v(r, "Registered At"))
        fg.lit(fg.reg.me, LIX.registrationIp, v(r, "Registration Ip"))
        if v(r, "Subscription Types"):
            raise ValueError("Registration.csv: Subscription Types now populated; add a mapping")


def map_articles(df, fg):
    for _, r in df.iterrows():
        if not r["Published"]:
            continue  # unpublished draft: not mapped (decision 2026-11-26; the draft was deleted on LinkedIn)
        a = fg.iri("article-" + slugify(r["Title"])[:60].strip("-"))
        if r["Url"]:
            fg.reg.articles[r["Url"]] = a
            fg.add(a, SCHEMA.url, URIRef(r["Url"]))
        fg.add(a, RDF.type, SCHEMA.Article)
        fg.add(a, SCHEMA.author, fg.reg.me)
        fg.lit(a, SCHEMA.headline, r["Title"])
        fg.date(a, SCHEMA.dateCreated, r["Created"])
        fg.date(a, SCHEMA.datePublished, r["Published"])
        fg.lit(a, SCHEMA.articleBody, r["Body"])
        fg.add(a, SCHEMA.archivedAt, URIRef(BASE + quote(f"{fg.export_rel}/Articles/Articles/{r['File']}")))


def map_shares(df, fg):
    for _, r in df.iterrows():
        s = fg.post(v(r, "ShareLink"))
        fg.add(s, SCHEMA.author, fg.reg.me)
        fg.date(s, SCHEMA.dateCreated, v(r, "Date"))
        # LinkedIn joins the lines of a multi-line post with '"\n"' (quote, newline, quote)
        fg.lit(s, SCHEMA.text, r["ShareCommentary"].replace('"\n"', "\n").strip())
        shared = v(r, "SharedUrl")
        if shared:
            fg.add(s, SCHEMA.sharedContent, fg.reg.articles.get(shared, URIRef(shared)))
        if v(r, "MediaUrl"):
            fg.add(s, SCHEMA.associatedMedia, URIRef(v(r, "MediaUrl")))
        # Visibility not mapped: MEMBER_NETWORK on every row, but the owner posts publicly (2026-11-26)


def map_instant_reposts(df, fg):
    for i, r in df.iterrows():
        a = fg.iri(f"repost-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.ShareAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, fg.post(v(r, "Link")))
        fg.date(a, SCHEMA.startTime, v(r, "Date"))


def map_comments(df, fg):
    for i, r in df.iterrows():
        c = fg.iri(f"comment-{i + 1}")
        fg.add(c, RDF.type, SCHEMA.Comment)
        fg.add(c, SCHEMA.author, fg.reg.me)
        fg.date(c, SCHEMA.dateCreated, v(r, "Date"))
        fg.lit(c, SCHEMA.text, r["Message"].strip())
        fg.add(c, SCHEMA.parentItem, fg.post(v(r, "Link")))


def map_reactions(df, fg):
    for i, r in df.iterrows():
        a = fg.iri(f"reaction-{i + 1}")
        kind = v(r, "Type")
        fg.add(a, RDF.type, SCHEMA.LikeAction if kind == "LIKE" else SCHEMA.ReactAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, fg.post(v(r, "Link")))
        fg.date(a, SCHEMA.startTime, v(r, "Date"))
        fg.lit(a, LIX.reactionType, kind)


def map_votes(df, fg):
    for i, r in df.iterrows():
        a = fg.iri(f"vote-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.VoteAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, fg.post(v(r, "Link")))
        fg.lit(a, SCHEMA.actionOption, v(r, "OptionText"))
        fg.date(a, SCHEMA.startTime, v(r, "Date"))


def map_saved_items(df, fg):
    for i, r in df.iterrows():
        a = fg.iri(f"saved-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.BookmarkAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, fg.post(v(r, "savedItem")))
        fg.date(a, SCHEMA.startTime, v(r, "CreatedTime"))


def map_recommendations(df, fg, direction):
    for i, r in df.iterrows():
        p = fg.named_person(f"{v(r, 'First Name')} {v(r, 'Last Name')}".strip())
        fg.lit(p, SCHEMA.jobTitle, v(r, "Job Title"))
        if v(r, "Company"):
            fg.add(p, SCHEMA.worksFor, fg.org(v(r, "Company")))
        rec = fg.iri(f"recommendation-{i + 1}")
        author, subject = (p, fg.reg.me) if direction == "received" else (fg.reg.me, p)
        fg.add(rec, RDF.type, SCHEMA.Recommendation)
        fg.add(rec, SCHEMA.author, author)
        fg.add(rec, SCHEMA.itemReviewed, subject)
        fg.lit(rec, SCHEMA.reviewBody, r["Text"].strip())
        fg.date(rec, SCHEMA.dateCreated, v(r, "Creation Date"))
        fg.lit(rec, LIX.recommendationStatus, v(r, "Status"))


def map_invitations(df, fg):
    for i, r in df.iterrows():
        a = fg.iri(f"invitation-{i + 1}")
        fg.add(a, RDF.type, LIX.ConnectionInvitation)
        fg.add(a, SCHEMA.agent, fg.person(v(r, "inviterProfileUrl"), name=v(r, "From")))
        fg.add(a, SCHEMA.recipient, fg.person(v(r, "inviteeProfileUrl"), name=v(r, "To")))
        fg.date(a, SCHEMA.startTime, v(r, "Sent At"))
        fg.lit(a, SCHEMA.description, r["Message"].strip())
        fg.lit(a, LIX.invitationDirection, v(r, "Direction"))


def map_events(df, fg):
    for i, r in df.iterrows():
        parts = v(r, "Event Time").split(" - ")
        if len(parts) != 2:
            raise ValueError(f"Events.csv: unexpected Event Time {v(r, 'Event Time')!r}")
        e = fg.iri(f"event-{i + 1}")
        fg.add(e, RDF.type, SCHEMA.Event)
        fg.lit(e, SCHEMA.name, v(r, "Event Name"))
        fg.date(e, SCHEMA.startDate, parts[0])
        fg.date(e, SCHEMA.endDate, parts[1])
        if v(r, "External Url"):
            fg.add(e, SCHEMA.url, URIRef(v(r, "External Url")))
        a = fg.iri(f"rsvp-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.RsvpAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, e)
        fg.lit(a, LIX.rsvpStatus, v(r, "Status"))


def map_member_follows(df, fg):
    for i, r in df.iterrows():
        a = fg.iri(f"follow-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.FollowAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, fg.named_person(v(r, "FullName")))
        fg.date(a, SCHEMA.startTime, v(r, "Date"))
        fg.lit(a, LIX.followStatus, v(r, "Status"))


def map_hashtag_follows(df, fg):
    for i, r in df.iterrows():
        t = fg.iri("hashtag-" + slugify(v(r, "HashTag")))
        fg.add(t, RDF.type, SCHEMA.DefinedTerm)
        fg.lit(t, SCHEMA.name, v(r, "HashTag"))
        a = fg.iri(f"follow-{i + 1}")
        fg.add(a, RDF.type, SCHEMA.FollowAction)
        fg.add(a, SCHEMA.agent, fg.reg.me)
        fg.add(a, SCHEMA.object, t)
        fg.date(a, SCHEMA.startTime, v(r, "CreatedTime"))
        fg.date(a, LIX.lastModified, v(r, "LastModifiedTime"))
        fg.lit(a, LIX.followStatus, v(r, "State"))


def map_notes(df, fg):
    if len(df):
        raise ValueError("Notes.csv now has rows; add a mapping")


MAPPERS = {
    "Profile.csv": map_profile,
    "Profile Summary.csv": map_profile_summary,
    "Positions.csv": map_positions,
    "Education.csv": map_education,
    "Publications.csv": map_publications,
    "Projects.csv": map_projects,
    "Certifications.csv": map_certifications,
    "Skills.csv": map_skills,
    "Company Follows.csv": map_company_follows,
    "Connections.csv": map_connections,
    "Endorsement_Received_Info.csv": lambda df, fg: map_endorsements(df, fg, "received"),
    "Endorsement_Given_Info.csv": lambda df, fg: map_endorsements(df, fg, "given"),
    "messages.csv": map_messages,
    "guide_messages.csv": map_messages,
    "Rich_Media.csv": map_rich_media,
    "Email Addresses.csv": map_emails,
    "PhoneNumbers.csv": map_phones,
    "Whatsapp Phone Numbers.csv": map_whatsapp,
    "Registration.csv": map_registration,
    "Articles": map_articles,
    "Shares.csv": map_shares,
    "InstantReposts.csv": map_instant_reposts,
    "Comments.csv": map_comments,
    "Reactions.csv": map_reactions,
    "Votes.csv": map_votes,
    "Saved_Items.csv": map_saved_items,
    "Recommendations_Received.csv": lambda df, fg: map_recommendations(df, fg, "received"),
    "Recommendations_Given.csv": lambda df, fg: map_recommendations(df, fg, "given"),
    "Invitations.csv": map_invitations,
    "Events.csv": map_events,
    "Member_Follows.csv": map_member_follows,
    "Hashtag_Follows.csv": map_hashtag_follows,
    "Notes.csv": map_notes,
}


# ---------------------------------------------------------------- output

def relativize(text):
    return text.replace("<" + BASE, "<")


def write_ttl(g, path, header):
    body = relativize(g.serialize(format="turtle"))
    path.write_text(header + body, encoding="utf-8")


def vocab_graph():
    g = Graph()
    g.bind("lix", LIX)
    doc = URIRef(BASE + "vocab.ttl")
    g.add((doc, RDF.type, URIRef("http://www.w3.org/2002/07/owl#Ontology")))
    g.add((doc, RDFS.label, Literal("Local terms for the LinkedIn export graph")))
    g.add((doc, RDFS.comment, Literal("Used only where schema.org or FOAF has no fitting property.")))
    for name, (label, comment, sup) in VOCAB.items():
        p = LIX[name]
        g.add((p, RDF.type, RDF.Property))
        g.add((p, RDFS.label, Literal(label)))
        g.add((p, RDFS.comment, Literal(comment)))
        g.add((p, RDFS.isDefinedBy, doc))
        if sup is not None:
            g.add((p, RDFS.subPropertyOf, sup))
    for name, (label, comment, sup) in VOCAB_CLASSES.items():
        c = LIX[name]
        g.add((c, RDF.type, RDFS.Class))
        g.add((c, RDFS.label, Literal(label)))
        g.add((c, RDFS.comment, Literal(comment)))
        g.add((c, RDFS.isDefinedBy, doc))
        g.add((c, RDFS.subClassOf, sup))
    return g


def build(export_dir, out_dir):
    graph_dir = out_dir / "graph"
    graph_dir.mkdir(parents=True, exist_ok=True)
    csvs = {}
    for p in export_dir.rglob("*.csv"):
        if p.name in csvs:
            raise ValueError(f"Duplicate CSV name in export: {p.name}")
        csvs[p.name] = p
    articles_dir = export_dir / "Articles" / "Articles"
    sources = dict(csvs)
    if articles_dir.is_dir():
        sources["Articles"] = articles_dir
    unmapped = sorted(set(sources) - set(MAPPERS) - SKIPPED)
    if unmapped:
        raise ValueError(f"No mapping for: {unmapped}. Add mappers or list in SKIPPED.")
    export_rel = os.path.relpath(export_dir.resolve(), graph_dir.resolve())
    reg = Registry()
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    profile = read_csv(csvs["Profile.csv"]).iloc[0]
    profile_name = f"{v(profile, 'First Name')} {v(profile, 'Last Name')}".strip()
    if "messages.csv" in csvs:
        derive_self_slug(read_csv(csvs["messages.csv"]), profile_name, reg)

    index = Graph()
    index.bind("void", VOID)
    index.bind("dcterms", DCTERMS)
    index.bind("lix", LIX)
    collection = URIRef(BASE + "index.ttl#collection")
    index.add((collection, RDF.type, VOID.Dataset))
    index.add((collection, DCTERMS.title, Literal(f"LinkedIn export knowledge graph — {profile_name}")))
    index.add((collection, DCTERMS.created, Literal(generated, datatype=XSD.dateTime)))
    index.add((collection, DCTERMS.source, Literal(export_dir.name)))
    for name in sorted(set(sources) & SKIPPED):
        index.add((collection, LIX.notMapped, Literal(str(sources[name].relative_to(export_dir)))))

    ds = Dataset()
    for name in BUILD_ORDER:
        if name not in sources:
            continue
        stem = Path(name).stem.replace(" ", "_")
        if name == "Articles":
            df = read_articles(sources[name])
            source_label = "Articles/Articles/*.html"
        elif name == "Comments.csv":
            df = read_comments(sources[name])
            source_label = name
        else:
            df = read_csv(sources[name])
            source_label = str(sources[name].relative_to(export_dir))
        fg = FileGraph(stem, reg)
        fg.export_rel = export_rel
        MAPPERS[name](df, fg)
        header = f"# Generated {generated} by build_graph.py from {export_dir.name}/{source_label} ({len(df)} rows)\n"
        write_ttl(fg.g, graph_dir / f"{stem}.ttl", header)

        sub = URIRef(f"{BASE}index.ttl#{stem}")
        index.add((collection, VOID.subset, sub))
        index.add((sub, RDF.type, VOID.Dataset))
        index.add((sub, DCTERMS.title, Literal(stem)))
        index.add((sub, VOID.dataDump, URIRef(f"{BASE}{stem}.ttl")))
        index.add((sub, LIX.sourceFile, Literal(source_label)))
        index.add((sub, LIX.sourceRows, Literal(len(df))))
        index.add((sub, VOID.triples, Literal(len(fg.g))))
        classes = {}
        for s, o in fg.g.subject_objects(RDF.type):
            classes.setdefault(o, set()).add(s)
        for cls, members in sorted(classes.items()):
            part = BNode()
            index.add((sub, VOID.classPartition, part))
            index.add((part, VOID["class"], cls))
            index.add((part, VOID.entities, Literal(len(members))))

        named = ds.graph(URIRef(f"{BASE}{stem}.ttl"))
        for t in fg.g:
            named.add(t)
        print(f"{name:32} rows={len(df):5}  triples={len(fg.g):6}")

    write_ttl(vocab_graph(), graph_dir / "vocab.ttl", f"# Generated {generated} by build_graph.py\n")
    write_ttl(index, graph_dir / "index.ttl", f"# Generated {generated} by build_graph.py\n")
    for prefix, ns in (("schema", SCHEMA), ("lix", LIX), ("foaf", FOAF)):
        ds.bind(prefix, ns)
    (graph_dir / "all.trig").write_text(
        f"# Generated {generated} by build_graph.py\n" + relativize(ds.serialize(format="trig")),
        encoding="utf-8",
    )
    return ds, index, profile_name, generated


# ---------------------------------------------------------------- overview

PREFIXES = f"""PREFIX schema: <https://schema.org/>
PREFIX lix: <{LIX}>
PREFIX void: <http://rdfs.org/ns/void#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX me: <{BASE}Profile.ttl#>
"""

QUERIES = {
    "career_network": """SELECT ?orgName (COUNT(DISTINCT ?p) AS ?n) WHERE {
  ?role a schema:EmployeeRole ; (schema:worksFor|schema:alumniOf) ?org .
  ?org schema:name ?orgName .
  me:me schema:knows ?p . ?p schema:worksFor ?org .
} GROUP BY ?orgName ORDER BY DESC(?n)""",
    "endorsers_talk": """SELECT ?name (COUNT(DISTINCT ?e) AS ?endorsements) (COUNT(DISTINCT ?m) AS ?messages) WHERE {
  { SELECT DISTINCT ?p WHERE { ?x a schema:EndorseAction ; schema:endorsee me:me ; schema:agent ?p } }
  ?e a schema:EndorseAction ; schema:endorsee me:me ; schema:agent ?p .
  ?p schema:name ?name .
  { ?m schema:sender ?p } UNION { ?m schema:recipient ?p }
} GROUP BY ?name ORDER BY DESC(?messages) ?name LIMIT 8""",
    "endorser_counts": """SELECT (COUNT(DISTINCT ?p) AS ?endorsers) (COUNT(DISTINCT ?t) AS ?alsoInMessages) WHERE {
  { SELECT DISTINCT ?p WHERE { ?x a schema:EndorseAction ; schema:endorsee me:me ; schema:agent ?p } }
  OPTIONAL { { ?m schema:sender ?p } UNION { ?m schema:recipient ?p } BIND(?p AS ?t) }
}""",
    "recommendations": """SELECT ?date ?dir ?name ?since (COUNT(DISTINCT ?m) AS ?messages) (COUNT(DISTINCT ?e) AS ?endorsements) WHERE {
  ?r a schema:Recommendation ; schema:dateCreated ?date ; schema:author ?a ; schema:itemReviewed ?s .
  BIND(IF(?a = me:me, ?s, ?a) AS ?q)
  BIND(IF(?a = me:me, "given", "received") AS ?dir)
  ?q schema:name ?name .
  OPTIONAL { ?q lix:nameMatch ?p .
    OPTIONAL { ?p lix:connectedOn ?since }
    OPTIONAL { { ?m schema:sender ?p } UNION { ?m schema:recipient ?p } }
    OPTIONAL { { ?e a schema:EndorseAction ; schema:agent ?p } UNION { ?e a schema:EndorseAction ; schema:endorsee ?p } } }
} GROUP BY ?date ?dir ?name ?since ORDER BY DESC(STR(?date))""",
    "engagement": """SELECT ?post (GROUP_CONCAT(DISTINCT ?k; separator="+") AS ?combo) WHERE {
  { ?x a schema:Comment ; schema:author me:me ; schema:parentItem ?post . BIND("comment" AS ?k) }
  UNION {
    VALUES (?t ?k) { (schema:LikeAction "reaction") (schema:ReactAction "reaction")
                     (schema:BookmarkAction "save") (schema:ShareAction "repost") (schema:VoteAction "vote") }
    ?x a ?t ; schema:agent me:me ; schema:object ?post . }
} GROUP BY ?post HAVING (COUNT(DISTINCT ?k) > 1)""",
    "timeline": """SELECT ?year ?kind (COUNT(?x) AS ?n) WHERE {
  { me:me schema:knows ?x . ?x lix:connectedOn ?d . BIND("connections" AS ?kind) }
  UNION { ?x a schema:SocialMediaPosting ; schema:author me:me ; schema:dateCreated ?d . BIND("posts" AS ?kind) }
  UNION { ?x a schema:Article ; schema:author me:me ; schema:dateCreated ?d . BIND("articles" AS ?kind) }
  UNION { ?x a schema:Comment ; schema:author me:me ; schema:dateCreated ?d . BIND("comments" AS ?kind) }
  UNION { ?x a schema:Message ; schema:sender me:me ; schema:dateSent ?d . BIND("messages sent" AS ?kind) }
  BIND(SUBSTR(STR(?d), 1, 4) AS ?year)
} GROUP BY ?year ?kind""",
    "articles": """SELECT ?created ?published ?headline ?url ?body WHERE {
  ?a a schema:Article ; schema:author me:me ; schema:headline ?headline ; schema:dateCreated ?created .
  OPTIONAL { ?a schema:datePublished ?published }
  OPTIONAL { ?a schema:url ?url }
  OPTIONAL { ?a schema:articleBody ?body }
} ORDER BY DESC(STR(COALESCE(?published, ?created)))""",
    "counts": """SELECT
  (COUNT(DISTINCT ?person) AS ?people) (COUNT(DISTINCT ?org) AS ?orgs)
  (COUNT(DISTINCT ?mine) AS ?writing) (COUNT(DISTINCT ?msg) AS ?messages) WHERE {
  { ?person a schema:Person } UNION { ?org a schema:Organization } UNION { ?org a schema:EducationalOrganization }
  UNION { ?mine schema:author me:me } UNION { ?msg a schema:Message }
}""",
    "classes": """SELECT ?class (COUNT(DISTINCT ?s) AS ?n) WHERE { ?s a ?class }
GROUP BY ?class ORDER BY DESC(?n)""",
}

PEOPLE_ACROSS_NOTE = """Computed from the named graphs, not one SPARQL query:
for each person identified by a LinkedIn profile URL, the set of graph files in which
the person's IRI occurs (as subject or object), plus the files of any name-only node
that points to the person with lix:nameMatch."""

PERSON_FILE_COLUMNS = [
    ("Connections", "Connection"),
    ("messages", "Messages"),
    ("Endorsement_Received_Info", "Endorsed me"),
    ("Endorsement_Given_Info", "I endorsed"),
    ("Recommendations_Received", "Recommended me"),
    ("Recommendations_Given", "I recommended"),
    ("Invitations", "Invitation"),
    ("Member_Follows", "I follow"),
]


def short(term):
    text = str(term)
    for prefix, ns in (("schema:", str(SCHEMA)), ("lix:", str(LIX)), ("foaf:", str(FOAF))):
        if text.startswith(ns):
            return prefix + text[len(ns):]
    return relativize("<" + text)[1:] if text.startswith(BASE) else text


def esc(x):
    return "" if x is None else html.escape(str(x))


def table(rows, headers, cls=""):
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table class='{cls}'><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def months_en(generated):
    months = ["January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December"]
    y, m = generated[:7].split("-")
    return f"{months[int(m) - 1]} {y}"


def from_line(stems):
    return "<p class='from'>From " + " · ".join(f"<code>{esc(x)}.ttl</code>" for x in stems) + "</p>"


def card(title, question, files, content, query_key=None, note="", wide=False):
    if query_key:
        how = f"<details><summary>SPARQL</summary><pre>{html.escape(QUERIES[query_key])}</pre></details>"
    else:
        how = f"<details><summary>How</summary><pre>{html.escape(PEOPLE_ACROSS_NOTE)}</pre></details>"
    note_html = f"<p class='note'>{note}</p>" if note else ""
    return (
        f"<section><h3>{esc(title)}</h3>"
        f"<p class='q'>{esc(question)}</p>{from_line(files)}"
        f"{content}{note_html}{how}</section>"
    )


def heat(value, top):
    if not value:
        return "<td class='h0'></td>"
    level = 1 + min(4, int(4 * value / top)) if top else 1
    return f"<td class='h{level}'>{value}</td>"


MIN_PUBLIC_COUNT = 3  # public page: no file combination shown for fewer people than this

KINGSLEY_POST = "https://www.linkedin.com/feed/update/urn:li:activity:7531147764165025792/"
KINGSLEY_DEMO = "https://linkeddata.uriburner.com/DAV/demos/daas/linkedin-anonymized-showcase-gpt_6-1.html"

LD_LESSONS = [
    "<b>Which post is this?</b> A post is one node, named by its LinkedIn URN. But the same post can be an "
    "<code>activity</code> URN in one file and a <code>ugcPost</code> URN in another, and nothing in the export links the two. "
    "So some comments and reactions on my own posts do not meet the post.",
    "<b>One post or two?</b> The 377 rows in <code>Shares.csv</code> collapse to 369 nodes. A post with a media attachment is "
    "exported twice, with the same URN. In a spreadsheet that is just two rows.",
    "<b>Who is this person?</b> Recommendations and followed members carry only a display name, no profile URL. "
    "A name is not an identifier, so they stay separate nodes. When the name equals exactly one person with a profile URL, "
    "the link is stated as a name match, not as identity.",
    "<b>Which organisation?</b> Organisations are matched by exact name. <i>AstraZeneca</i> and <i>AstraZeneca R&amp;D</i> "
    "are two nodes, and the graph shows it. Whether they should be one is a decision, not a fact in the data.",
    "<b>Who am I?</b> My own profile URL is not in <code>Profile.csv</code>. It had to be found in <code>messages.csv</code>, "
    "as the one sender URL with my name.",
    "<b>How precise is a date?</b> \"Mar 2026\" is a year and month, \"2026-11-16 16:53:07\" has no time zone. "
    "Typed literals make that visible instead of padding the date with a day or a zone the export does not give.",
]

EXPORT_QUIRKS = [
    "<code>Comments.csv</code> is not valid CSV: multi-line comments, inner quotes escaped as <code>\\\"</code>.",
    "Multi-line posts in <code>Shares.csv</code> have their lines joined by quote&nbsp;newline&nbsp;quote.",
    "Every post says <code>Visibility = MEMBER_NETWORK</code>, also my public ones. Not mapped.",
    "Unpublished article drafts are exported too, named after a timestamp, with \"Published on ---\". Skipped.",
    "From December 2026 the export no longer includes connections' email addresses, current companies or job titles.",
]


def intro_html(profile_name, generated, public):
    months = ["January", "February", "March", "April", "May", "June", "July",
              "August", "September", "October", "November", "December"]
    y, m, d = generated[:10].split("-")
    date = f"{int(d)} {months[int(m) - 1]} {y}"
    crumbs = (f"<p class='crumbs'>{esc(profile_name)} · {date} · <a href='../'>Back to Workbench</a></p>"
              if public else f"<p class='crumbs'>{esc(profile_name)} · {date} · local copy, names shown, not for publishing</p>")
    return f"""{crumbs}
<h1>My LinkedIn, as one knowledge graph</h1>
<p class="lead">LinkedIn lets you download your own data as a zip of CSV files. Kingsley Idehen
<a href="{KINGSLEY_POST}">posted a recipe</a> for turning that export into an RDF knowledge graph with an AI agent.
I tried it on my own export, with Claude as the agent. This page shows what the graph can answer
that the files cannot.{" Other people are counted here, not named." if public else ""}</p>
<p>A note on timing: the download as we know it seems to be going away, or at least shrinking.
Kingsley wrote that the current version of the export expires at the end of November 2026, and LinkedIn's
download page says that from December 2026 it no longer includes connections' email addresses, current companies
or job titles.</p>"""


def build_overview(ds, index, profile_name, generated, page_path, public=False):
    me = URIRef(BASE + "Profile.ttl#me")
    g = Graph()
    files = {}
    for ctx in ds.graphs():
        name = str(ctx.identifier)
        if not name.startswith(BASE):
            continue
        stem = name[len(BASE):].removesuffix(".ttl")
        for s, p, o in ctx:
            g.add((s, p, o))
            files.setdefault(s, set()).add(stem)
            if isinstance(o, URIRef):
                files.setdefault(o, set()).add(stem)

    def run(key):
        return list(g.query(PREFIXES + QUERIES[key]))

    total = sum(int(index.value(s, VOID.triples)) for s in index.objects(None, VOID.subset))
    n_files = len(list(index.objects(None, VOID.subset)))
    n_csv = n_files - 1 + len(list(index.objects(None, LIX.notMapped)))  # subsets include the Articles folder
    people, orgs, writing, messages = run("counts")[0]

    # People across files
    for q, p in g.subject_objects(LIX.nameMatch):
        files.setdefault(p, set()).update(files.get(q, set()))
    url_people = {p for p in g.subjects(SCHEMA.sameAs, None)
                  if (p, RDF.type, SCHEMA.Person) in g and p != me}
    ranked = sorted(url_people, key=lambda p: (-len(files.get(p, ())), str(g.value(p, SCHEMA.name))))
    in_3_plus = sum(1 for p in url_people if len(files.get(p, ())) >= 3)
    shown = ranked[:10]
    cols = [(stem, label) for stem, label in PERSON_FILE_COLUMNS
            if any(stem in files.get(p, set()) for p in shown)]
    rows = []
    for p in shown:
        fs = files.get(p, set())
        rows.append([esc(g.value(p, SCHEMA.name))]
                    + [("<span class='dot'>●</span>" if stem in fs else "") for stem, _ in cols])
    people_html = (
        f"<p class='big'>{in_3_plus}</p><p class='bigcap'>people appear in three or more files</p>"
        + table(rows, ["Person"] + [label for _, label in cols], "matrix")
    )
    if public:
        combos_p = {}
        for p in url_people:
            fs = frozenset(stem for stem, _ in PERSON_FILE_COLUMNS if stem in files.get(p, set()))
            if len(fs) >= 3:
                combos_p[fs] = combos_p.get(fs, 0) + 1
        top = sorted(((fs, n) for fs, n in combos_p.items() if n >= MIN_PUBLIC_COUNT),
                     key=lambda kv: (-len(kv[0]), -kv[1]))[:8]
        cols = [(stem, label) for stem, label in PERSON_FILE_COLUMNS if any(stem in fs for fs, _ in top)]
        rows = [[f"<b>{n}</b>"] + [("<span class='dot'>●</span>" if stem in fs else "") for stem, _ in cols]
                for fs, n in top]
        people_html = (
            f"<p class='big'>{in_3_plus}</p><p class='bigcap'>people appear in three or more files. "
            "Each row is one combination of files, with the number of people who appear in exactly those. "
            f"Combinations with fewer than {MIN_PUBLIC_COUNT} people are left out.</p>"
            + table(rows, ["People"] + [label for _, label in cols], "matrix")
        )

    # Career meets network
    career = run("career_network")
    career_html = table([(esc(r[0]), f"<b>{r[1]}</b>") for r in career], ["Employer (Positions)", "Connections working there"])

    # Endorsers who also talk
    endorsers, talk = run("endorser_counts")[0]
    if public:
        talkers = set(g.objects(None, SCHEMA.sender)) | set(g.objects(None, SCHEMA.recipient))
        received = [(e, g.value(e, SCHEMA.agent)) for e in g.subjects(SCHEMA.endorsee, me)
                    if (e, RDF.type, SCHEMA.EndorseAction) in g]
        all_e = len(received)
        from_c = sum(1 for _, p in received if p in talkers)
        endorse_html = (
            f"<p class='big'>{talk} <span class='of'>of {endorsers}</span></p>"
            f"<p class='bigcap'>people who endorsed me also appear in my messages</p>"
            f"<p class='big'>{from_c} <span class='of'>of {all_e}</span></p>"
            f"<p class='bigcap'>endorsements come from those people</p>"
        )
    else:
        endorse_html = (
            f"<p class='big'>{talk} <span class='of'>of {endorsers}</span></p>"
            f"<p class='bigcap'>people who endorsed me also appear in my messages</p>"
            + table([(esc(r[0]), r[1], r[2]) for r in run("endorsers_talk")], ["Name", "Endorsements", "Messages"])
        )

    # Recommendations traced into the network
    rec_rows = run("recommendations")
    if public:
        n_recs = len(rec_rows)
        received = sum(1 for r in rec_rows if str(r[1]) == "received")
        linked = [r for r in rec_rows if r[3] is not None]
        before = sum(1 for r in linked if str(r[3])[:4] <= str(r[0])[:4])
        with_msgs = sum(1 for r in rec_rows if int(r[4]) > 0)
        with_end = sum(1 for r in rec_rows if int(r[5]) > 0)
        recs_html = (
            f"<p class='big'>{n_recs}</p><p class='bigcap'>recommendations, {received} received and {n_recs - received} given</p>"
            + table([
                ("Person is one of my connections", f"{len(linked)} of {n_recs}"),
                ("Connected in or before the year of the recommendation", f"{before} of {len(linked)}"),
                ("Person also appears in my messages", f"{with_msgs} of {n_recs}"),
                ("Endorsements between us, either way", f"{with_end} of {n_recs}"),
            ], ["", "Recommendations"])
        )
    else:
        recs_html = table(
            [(esc(str(r[0])[:4]), esc(r[1]), esc(r[2]), esc(str(r[3])[:4]) if r[3] else "–", r[4], r[5]) for r in rec_rows],
            ["Year", "", "Person", "Connected", "Msgs", "Endorsements"],
        )

    # Engagement combinations
    combos = {}
    for _post, combo in run("engagement"):
        key = " + ".join(sorted(str(combo).split("+")))
        combos[key] = combos.get(key, 0) + 1
    engaged = sum(combos.values())
    engage_html = (
        f"<p class='big'>{engaged}</p><p class='bigcap'>posts by others that I engaged with in more than one way</p>"
        + table([(esc(k), n) for k, n in sorted(combos.items(), key=lambda kv: -kv[1])], ["Combination", "Posts"])
    )

    # Timeline
    kinds = ["connections", "posts", "articles", "comments", "messages sent"]
    tl = {}
    for year, kind, n in run("timeline"):
        tl.setdefault(str(year), {})[str(kind)] = int(n)
    tops = {k: max((tl[y].get(k, 0) for y in tl), default=0) for k in kinds}
    years = sorted(tl)
    tl_rows = "".join(
        f"<tr><td>{esc(k)}</td>" + "".join(heat(tl[y].get(k, 0), tops[k]) for y in years) + "</tr>"
        for k in kinds
    )
    timeline_html = (
        "<div class='tw'><table class='heat'><thead><tr><th></th>"
        + "".join(f"<th>{esc(y[2:])}</th>" for y in years)
        + f"</tr></thead><tbody>{tl_rows}</tbody></table></div>"
        + "<p class='note'>Years as '05 … '26. Shading is relative within each row.</p>"
    )

    cards = [
        card("People across my LinkedIn life", "Who shows up in several parts of the export?",
             [s for s, _ in PERSON_FILE_COLUMNS], people_html, None,
             "A person is one node, however many files mention them. Name-only persons count via lix:nameMatch.", wide=True),
        card("Where my career meets my network", "How many of my connections work at my own employers?",
             ["Positions", "Connections"], career_html, "career_network",
             "Joins on the organisation node: same exact name in both files."),
        card("Posts I engaged with in more than one way", "One post node, many actions.",
             ["Comments", "Reactions", "Saved_Items", "InstantReposts", "Votes"], engage_html, "engagement"),
        card("Endorsers I also talk with", "Which endorsements come from people I actually correspond with?",
             ["Endorsement_Received_Info", "messages", "Connections"], endorse_html,
             "endorser_counts" if public else "endorsers_talk"),
        card("Recommendations, traced into the network", "Who recommended whom, and what else connects us?",
             ["Recommendations_Given", "Recommendations_Received", "Connections", "messages",
              "Endorsement_Received_Info", "Endorsement_Given_Info"],
             recs_html, "recommendations",
             "Recommendations carry only a name; linked to connections via lix:nameMatch."
             + (" Counts only on this page." if public else "")),
        card("One timeline from five files", "Network growth next to my own writing.",
             ["Connections", "Shares", "Articles", "Comments", "messages"], timeline_html, "timeline", wide=True),
    ]

    article_rows = run("articles")
    months_short = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    art_html, year = [], None
    for created, published, headline, url, body in article_rows:
        day = str(published or created)[:10]
        if day[:4] != year:
            year = day[:4]
            art_html.append(f"<tr class='yr'><td colspan='2'>{year}</td></tr>")
        title = f"<a href='{esc(url)}'>{esc(headline)}</a>" if url else esc(headline)
        art_html.append(
            f"<tr><td class='d'>{int(day[8:10])} {months_short[int(day[5:7]) - 1]}</td>"
            f"<td>{title}</td></tr>"
        )
    articles = (
        "<table class='articles'><thead><tr><th>Published</th><th>Article</th></tr></thead>"
        f"<tbody>{''.join(art_html)}</tbody></table>"
    )
    file_rows = []
    for sub in sorted(index.objects(None, VOID.subset), key=str):
        stem = str(index.value(sub, DCTERMS.title))
        file_rows.append((
            f"{esc(stem)}.ttl" if public else f"<a href='graph/{stem}.ttl'>{esc(stem)}.ttl</a>",
            esc(index.value(sub, LIX.sourceRows)),
            esc(index.value(sub, VOID.triples)),
            ", ".join(
                f"{short(index.value(p, VOID['class']))}&nbsp;{index.value(p, VOID.entities)}"
                for p in sorted(index.objects(sub, VOID.classPartition), key=lambda p: str(index.value(p, VOID["class"])))
            ),
        ))
    not_mapped = ", ".join(sorted(str(x) for x in index.objects(None, LIX.notMapped)))
    classes = table([(esc(short(r[0])), esc(r[1])) for r in run("classes")], ["Class", "Entities"])
    if public:
        repo = "https://github.com/kerfors/workbench/blob/main/linkedin-graph/"
        inventory_note = (f"The graph files stay local. The generator is <a href='{repo}build_graph.py'>build_graph.py</a> "
                          f"(Python, pandas, rdflib), and the <a href='{repo}README.md'>README</a> has the modelling decisions "
                          "and how to run it on your own export.")
    else:
        inventory_note = ("The graph: one Turtle file per export file in <code>graph/</code>, plus "
                          "<a href='graph/index.ttl'>index.ttl</a> (VoID), <a href='graph/vocab.ttl'>vocab.ttl</a> "
                          "(local terms) and <a href='graph/all.trig'>all.trig</a> (all files as named graphs).")
    ld_lessons = "".join(f"<li>{x}</li>" for x in LD_LESSONS)
    quirks = "".join(f"<li>{x}</li>" for x in EXPORT_QUIRKS)

    local_text = (
        "The graph itself stays on my own computer. It holds messages, names and contact details of other people, "
        "so only this overview and the generator are published."
        if public else
        "This is the local copy of the overview. It names people and is not for publishing."
    )
    page = f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>My LinkedIn, as one knowledge graph – Workbench</title>
<style>
  body {{ margin: 0; background: #fbfaf7; color: #1d2733;
         font-family: Inter, "Helvetica Neue", Arial, sans-serif; line-height: 1.55; }}
  main {{ max-width: 820px; margin: 0 auto; padding: 24px 16px 56px; }}
  a {{ color: #2f6db5; }}
  .crumbs {{ font-size: 0.9rem; }}
  h1 {{ margin: 0.2em 0 0.3em; }}
  h2 {{ margin-top: 1.8em; font-size: 1.25rem; }}
  h3 {{ margin: 1.6em 0 0.2em; font-size: 1.05rem; }}
  .lead {{ font-size: 1.08rem; color: #33404d; }}
  code {{ font-size: 0.85em; background: #f1eee7; padding: 1px 4px; border-radius: 3px; overflow-wrap: anywhere; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.9rem; margin: 8px 0; }}
  th, td {{ text-align: left; vertical-align: top; padding: 6px 8px; border-bottom: 1px solid #e3e0d8; }}
  th {{ background: #f1eee7; }}
  .tw {{ overflow-x: auto; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 14px 0; }}
  .stats div {{ background: #fff; border: 1px solid #e3e0d8; border-radius: 4px; padding: 10px 12px; }}
  .stats strong {{ display: block; font-size: 1.5rem; }}
  .stats span {{ color: #4a5764; font-size: 0.85rem; }}
  .key {{ background: #fff; border: 1px solid #e3e0d8; border-left: 4px solid #2f6db5; border-radius: 4px;
         padding: 12px 16px; margin: 18px 0; font-size: 1.08rem; }}
  .q {{ margin: 0 0 0.2em; color: #33404d; }}
  .from {{ margin: 0 0 0.6em; font-size: 0.82rem; color: #6b7682; }}
  .big {{ font-size: 1.5rem; font-weight: 700; margin: 0.3em 0 0; }}
  .big .of {{ font-size: 1rem; font-weight: 400; color: #4a5764; }}
  .bigcap {{ margin: 0 0 0.6em; color: #4a5764; font-size: 0.9rem; }}
  .note {{ color: #6b7682; font-size: 0.85rem; margin: 0.4em 0 0; }}
  table.matrix td:not(:first-child), table.matrix th:not(:first-child) {{ text-align: center; }}
  table.matrix th {{ font-size: 0.78rem; }}
  .dot {{ color: #2f6db5; }}
  table.heat {{ font-size: 0.72rem; }}
  table.heat td, table.heat th {{ text-align: center; padding: 4px 2px; }}
  table.heat td:first-child {{ text-align: left; white-space: nowrap; padding-right: 6px; }}
  .h1 {{ background:#eef3f8; }} .h2 {{ background:#d6e3ef; }} .h3 {{ background:#b3cbe2; }} .h4 {{ background:#87aacd; }} .h5 {{ background:#5c87b3; color:#fff; }}
  details {{ margin: 0.4em 0 0; }} summary {{ cursor: pointer; color: #6b7682; font-size: 0.85rem; }}
  details pre {{ background: #f1eee7; padding: 8px 10px; font-size: 0.78rem; overflow-x: auto; white-space: pre-wrap; border-radius: 4px; }}
  table.articles td.d {{ white-space: nowrap; color: #6b7682; width: 4.5em; }}
  table.articles tr.yr td {{ font-weight: 700; padding-top: 14px; border-bottom: 1px solid #d6d2c8; }}
  .date {{ color: #6b7682; font-size: 0.85rem; }}
</style>
</head>
<body>
<main>
{intro_html(profile_name, generated, public)}

<div class="stats">
<div><strong>{n_csv}</strong><span>CSV files in the export, plus a folder of articles</span></div>
<div><strong>{n_files}</strong><span>graph files, one per mapped export file</span></div>
<div><strong>{total:,}</strong><span>triples</span></div>
<div><strong>{people}</strong><span>people, {orgs} organisations</span></div>
<div><strong>{writing}</strong><span>posts, comments, articles and more that I wrote</span></div>
</div>

<h2>Background</h2>
<p>This page is on my <a href='../'>Workbench</a>: projects in my professional field, clinical trial data, standards and Linked Data.
I have argued for Linked Data since my first RDF paper,
<a href="../hemsidor-1997-2004/sidor/viktoria/www9/ExtRDF.htm"><i>Extensible use of RDF in a Business Context</i></a>,
at the WWW9 conference in Amsterdam in 2000. It is among <a href="../hemsidor-1997-2004/">my home pages from Viktoriainstitutet</a>,
also on this Workbench (in Swedish). From 2010 to 2016 I wrote about Linked Data on my blog
<a href="https://kerfors.blogspot.com/">Linked Data for Enterprises</a>.</p>
<p>So when Kingsley's post came, I tried it: export the data, unzip it, and ask the agent for a knowledge graph in Turtle,
with schema.org and with identifiers scoped to each file. LinkedIn gave me two downloads, a quick basic one and the
complete archive a day later.</p>
<p>I mapped my own content and my network: profile, positions, connections, messages, endorsements, posts, comments,
articles, reactions, recommendations, invitations, events and follows. Not LinkedIn's ads, inferences, credibility
scores, logins or search history. {local_text}</p>
<p class="key">In the CSV files, a person in Connections, the same person in messages and the same person in
the endorsements are three rows in three tables, with no shared key. In the graph they are one node, minted once and
referenced from the other files. That is what makes the questions below possible.</p>

<h2>What the graph can answer</h2>
<p>Each answer needs several export files. The line under each question names them.</p>
{''.join(cards)}

<h2>What Linked Data asked for early</h2>
<p>Linked Data brings the fine details out early, at the data level, instead of leaving them to whatever code reads
the files later. Here it was identity: to make one node per person, post and organisation, every file had to agree
on what a person, a post and an organisation is.</p>
<ul>{ld_lessons}</ul>
<p>Some things are just export quirks, which any reader of the files will meet:</p>
<ul class="note">{quirks}</ul>

<h2>My articles</h2>
<p>The export also has my LinkedIn articles, {len(article_rows)} of them, with their full text.</p>
{articles}

<h2>Data and code</h2>
<p>{inventory_note}</p>
<details><summary>All graph files, with triples and classes</summary>
<div class="tw">{table(file_rows, ["Graph file", "Source rows", "Triples", "Classes (entities)"])}</div>
<p class="note">Present in the export but not mapped: {esc(not_mapped)}.</p>
<div class="tw">{classes}</div>
</details>
<p>Recipe: <a href="{KINGSLEY_POST}">Kingsley Idehen's post</a>, and his <a href="{KINGSLEY_DEMO}">demo on synthetic data</a>.</p>

<p style="color:#6b7682; font-size:0.9rem">{esc(profile_name)}, {months_en(generated)}.</p>
</main>
</body>
</html>
"""
    page_path.write_text(page, encoding="utf-8")


def main():
    if len(sys.argv) not in (3, 4):
        raise SystemExit("Usage: python build_graph.py <export_folder> <output_folder> [<public_folder>]")
    export_dir, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
    if not export_dir.is_dir():
        raise SystemExit(f"Not a folder: {export_dir}")
    ds, index, profile_name, generated = build(export_dir, out_dir)
    build_overview(ds, index, profile_name, generated, out_dir / "index.html")
    print(f"Wrote {out_dir / 'graph'} and {out_dir / 'index.html'}")
    if len(sys.argv) == 4:
        public_dir = Path(sys.argv[3])
        if not public_dir.is_dir():
            raise SystemExit(f"Not a folder: {public_dir}")
        build_overview(ds, index, profile_name, generated, public_dir / "index.html", public=True)
        print(f"Wrote {public_dir / 'index.html'} (public: other people counted, not named)")


if __name__ == "__main__":
    main()
