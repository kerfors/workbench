"""Build index.html from verbs.json (extracted) and translations.csv (mine).

    python build_page.py

Stops if a verb has no translation, if a translation has no verb, or if a
Swedish cell is empty. The page lists the verbs in the order of the source.
"""

import csv
import html
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "https://github.com/kerfors/workbench/tree/main/spinner-verbs"
MARKS = {"invented": "✱", "verbed": "°", "": ""}
MARK_TITLES = {"invented": "påhittat ord", "verbed": "substantiv eller adjektiv gjort till verb"}


def load():
    verbs = json.loads((HERE / "verbs.json").read_text(encoding="utf-8"))
    with open(HERE / "translations.csv", encoding="utf-8", newline="") as f:
        rows = {r["english"]: r for r in csv.DictReader(f)}
    wanted = verbs["working"] + verbs["done"]
    missing = [w for w in wanted if w not in rows]
    extra = [w for w in rows if w not in wanted]
    empty = [w for w, r in rows.items() if not r["swedish"].strip()]
    unknown = [w for w, r in rows.items() if r["coined"] not in MARKS]
    if missing or extra or empty or unknown:
        sys.exit(f"missing: {missing}\nextra: {extra}\nempty: {empty}\nunknown coined: {unknown}")
    return verbs, rows


def table(words, rows):
    out = ['<div class="tw"><table>',
           "<thead><tr><th>Engelska</th><th>Svenska</th><th>Kommentar</th></tr></thead><tbody>"]
    for w in words:
        r = rows[w]
        mark = MARKS[r["coined"]]
        mark = f' <span class="mark" title="{MARK_TITLES[r["coined"]]}">{mark}</span>' if mark else ""
        note = r["note"]
        if r["linkedin"]:
            note = f"{note}; använt i LinkedIn-inlägget" if note else "använt i LinkedIn-inlägget"
        out.append(f"<tr><td lang=\"en\">{html.escape(w)}{mark}</td>"
                   f"<td>{html.escape(r['swedish'])}</td>"
                   f"<td class=\"note\">{html.escape(note)}</td></tr>")
    out.append("</tbody></table></div>")
    return "\n".join(out)


def main():
    verbs, rows = load()
    working, done = verbs["working"], verbs["done"]
    invented = sum(1 for w in working + done if rows[w]["coined"] == "invented")
    verbed = sum(1 for w in working + done if rows[w]["coined"] == "verbed")

    page = f"""<!DOCTYPE html>
<html lang="sv"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Claude Codes spinnerverb på svenska – Workbench</title>
<style>
  body {{ margin: 0; background: #fbfaf7; color: #1d2733;
         font-family: Inter, "Helvetica Neue", Arial, sans-serif; line-height: 1.55; }}
  main {{ max-width: 820px; margin: 0 auto; padding: 24px 16px 56px; }}
  a {{ color: #2f6db5; }}
  .crumbs {{ font-size: 0.9rem; }}
  h1 {{ margin: 0.2em 0 0.3em; }}
  h2 {{ margin-top: 1.8em; font-size: 1.25rem; }}
  .lead {{ font-size: 1.08rem; color: #33404d; }}
  code {{ font-size: 0.85em; background: #f1eee7; padding: 1px 4px; border-radius: 3px; overflow-wrap: anywhere; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.9rem; margin: 8px 0; }}
  th, td {{ text-align: left; vertical-align: top; padding: 5px 8px; border-bottom: 1px solid #e3e0d8; }}
  th {{ background: #f1eee7; }}
  .tw {{ overflow-x: auto; }}
  .stats {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin: 14px 0; }}
  .stats div {{ background: #fff; border: 1px solid #e3e0d8; border-radius: 4px; padding: 10px 12px; }}
  .stats strong {{ display: block; font-size: 1.5rem; }}
  .stats span {{ color: #4a5764; font-size: 0.85rem; }}
  td.note {{ color: #6b7682; font-size: 0.82rem; }}
  .mark {{ color: #b5542f; font-weight: 700; }}
  .li {{ font-size: 0.7rem; color: #fff; background: #2f6db5; border-radius: 3px; padding: 0 4px; vertical-align: 1px; }}
  .small {{ color: #6b7682; font-size: 0.85rem; }}
</style>
</head><body><main>
<p class="crumbs"><a href="../">Workbench</a></p>
<h1>Claude Codes spinnerverb på svenska</h1>
<p class="lead">Medan Claude Code arbetar står ett ord bredvid spinnern som säger vad den håller på med:
<em lang="en">Ruminating</em>, <em lang="en">Lollygagging</em>, <em lang="en">Schlepping</em>. När Claude är klar
avslutas svaret med ett ord i dåtid: <em lang="en">Brewed for 2m 10s</em>. Här är alla orden, med svensk
översättning. December 2026.</p>

<div class="stats">
<div><strong>{len(working)}</strong><span>verb medan Claude arbetar</span></div>
<div><strong>{len(done)}</strong><span>verb när Claude är klar</span></div>
<div><strong>{invented}</strong><span>påhittade ord ✱</span></div>
<div><strong>{verbed}</strong><span>substantiv gjorda till verb °</span></div>
</div>

<p>Verben medan Claude arbetar har jag översatt i nutid, som i <em>Claude idisslar</em>.
Verben när Claude är klar står i dåtid. ✱ markerar ett påhittat ord, ° ett substantiv eller adjektiv
som gjorts till verb. Den indelningen är min egen. Ordböckerna är inte eniga, särskilt inte mellan
amerikansk och brittisk engelska.
Kommentaren "använt i LinkedIn-inlägget" markerar de åtta ord jag använde där.</p>

<h2>Working verbs: medan Claude arbetar</h2>
{table(working, rows)}

<h2>Done verbs: när Claude är klar</h2>
{table(done, rows)}

<h2>Källan</h2>
<p>Orden kommer från själva programmet: Claude Code version <strong>{html.escape(verbs['version'])}</strong>,
npm-paketet <code>{html.escape(verbs['source'].removeprefix('npm '))}</code>, läst {html.escape(verbs['extracted'])}.
Listorna heter <code>WORKING_VERBS</code> och <code>DONE_VERBS</code> i binärfilen.</p>
<p>Fansajten <a href="https://verbs-of-claude.pages.dev/all-verbs.html">The Verbs of Claude</a> visar orden
i ett galleri, och en del av dem är illustrerade.</p>
<p>Ett kuriosum: Claude Code-tillägget för VS Code har en egen, kortare lista. Den har 82 ord och inga
done verbs. 81 av orden finns också i listan ovan, men ett är nytt: <em lang="en">Sussing</em> (luskar).
Det gäller både version 2.1.337 och 2.1.347 av tillägget, hämtat från Open VSX.</p>

<h2>Varför listan slutar vid 2.1.337</h2>
<p>Från version 2.1.339 (7 december 2026) levereras Claude Code som kompilerad bytekod. Orden finns kvar
i programmet, men inte längre som två listor som går att läsa ut. Listan här gäller därför version 2.1.337,
och den uppdateras inte automatiskt.</p>
<p>Jag har bett Anthropic publicera listorna:
<a href="https://github.com/anthropics/claude-code/issues/117445">issue #117445</a>.</p>
<p class="small">Källa och skript: <a href="{REPO}">spinner-verbs på GitHub</a>.
<a href="https://kerfors.github.io/">Kerstin Forsberg</a></p>
</main></body></html>
"""
    (HERE / "index.html").write_text(page, encoding="utf-8")
    print(f"index.html: {len(working)} + {len(done)} verbs")


if __name__ == "__main__":
    main()
