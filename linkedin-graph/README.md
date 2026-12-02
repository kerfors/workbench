# My LinkedIn, as one knowledge graph

A Workbench project from November 2026. Kingsley Idehen posted a recipe on LinkedIn: export your
LinkedIn data and let an AI agent turn it into an RDF knowledge graph with schema.org
(https://www.linkedin.com/feed/update/urn:li:activity:7531147764165025792/).
I tried it on my own export, with Claude as the agent.

`index.html` is the overview. It is built from my local graph. Other people are counted
there, not named, and file combinations with fewer than 3 people are left out.

**The graph and the export are not in this repo.** They hold messages, names and contact
details of other people. Only the generator and the overview are published.

## Run it on your own export

Needs Python with `pandas` and `rdflib`. Unzip LinkedIn's complete export to a folder, then:

    python build_graph.py <export_folder> <output_folder> [<public_folder>]

- `<output_folder>/graph/` gets one Turtle file per export file, plus `index.ttl` (VoID),
  `vocab.ttl` (local terms) and `all.trig` (all files as named graphs).
- `<output_folder>/index.html` is the full overview, with names. Keep it local.
- `<public_folder>/index.html` (optional) is the version without other people's names.

The build stops on an export file it has no mapping for, and on unknown date formats.
LinkedIn changes the export now and then, so expect to add a mapping.

## How the graph is built

- One Turtle file per export file. Relative IRIs scoped to the file that mints them:
  `<Positions.ttl#position-1>`, `<Profile.ttl#me>`, `<Connections.ttl#in-<slug>>`.
- A person, organisation or post is minted once, in the first file that sees it, and
  referenced from the other files. That is what lets questions cross file boundaries.
- Person identity is the LinkedIn profile slug, with `schema:sameAs` to the profile URL.
  My own profile URL is not in `Profile.csv`; it is taken from `messages.csv`.
- Organisation identity is the exact name string. Not verified beyond that.
- Post identity is the LinkedIn URN (`urn:li:activity:…`, `ugcPost`, `share`, `groupPost`, `article`).
- Persons known only by a display name (recommendations, followed members) are kept per
  file. When the name equals exactly one person with a profile URL, they get `lix:nameMatch`
  to that person: a string match, not identity.
- schema.org first, FOAF for agents without a profile. Local terms (`lix:`) only where
  schema.org has nothing fitting, defined in `vocab.ttl`.
- Dates keep their precision: `xsd:gYear`, `xsd:gYearMonth`, `xsd:date`, `xsd:dateTime`.
  Timestamps without a time zone in the export stay without one.

| Export file | Modelled as |
| --- | --- |
| Profile, Positions, Education | `schema:Person`, `schema:EmployeeRole` / `schema:OrganizationRole` |
| Publications, Projects, Certifications, Skills | `schema:CreativeWork`, `schema:Project`, `schema:EducationalOccupationalCredential`, `schema:DefinedTerm` |
| Connections | `schema:Person`, `schema:knows`, `lix:connectedOn` |
| messages | `schema:Conversation`, `schema:Message` |
| Endorsements | `schema:EndorseAction` |
| Articles (HTML) | `schema:Article` with the text |
| Shares, Comments | `schema:SocialMediaPosting`, `schema:Comment` (`parentItem` = the post) |
| Reactions, Saved items, Reposts, Votes | `schema:LikeAction` / `ReactAction`, `BookmarkAction`, `ShareAction`, `VoteAction` |
| Recommendations | `schema:Recommendation` |
| Invitations | `lix:ConnectionInvitation` (a `schema:CommunicateAction`) |
| Events, Company/Member/Hashtag follows | `schema:Event` + `schema:RsvpAction`, `schema:FollowAction` |

Not mapped, by choice: ads, LinkedIn's inferences and credibility scores, logins, search
queries, learning, receipts, verifications. They are listed in `index.ttl` as `lix:notMapped`.

## What Linked Data asked for early

To make one node per person, post and organisation, every export file has to agree on
what a person, a post and an organisation is. That raised identity questions early:

- **Which post?** The same post can be an `activity` URN in one file and a `ugcPost` URN
  in another. Nothing in the export links the two.
- **One post or two?** 377 rows in `Shares.csv` are 369 posts: a post with media is
  exported twice, with the same URN.
- **Who is this person?** Recommendations and followed members have only a display name.
  A name is not an identifier; `lix:nameMatch` states the link as a string match.
- **Which organisation?** Exact name: "AstraZeneca" and "AstraZeneca R&D" are two nodes.
- **Who am I?** My own profile URL is not in `Profile.csv`, only in `messages.csv`.
- **How precise is a date?** Year-month, date, or a timestamp without time zone, kept
  as given.

## Export quirks

- `Comments.csv` is not valid CSV: multi-line comments, inner quotes escaped as `\"`.
  Read as records that start with a timestamp and a link.
- Multi-line posts in `Shares.csv` have their lines joined by quote, newline, quote.
  The same rule holds in every multi-line post, so it is replaced by a plain newline.
- Every post says `Visibility = MEMBER_NETWORK`, also public ones. Not mapped.
- Unpublished article drafts are exported too: named after a timestamp, with no URL and
  "Published on ---". The build skips them.
- From December 2026 the export no longer includes connections' email addresses,
  current companies or job titles.
