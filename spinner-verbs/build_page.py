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
           "<thead><tr><th>English</th><th lang=\"sv\">Svenska</th><th>Note</th></tr></thead><tbody>"]
    for w in words:
        r = rows[w]
        mark = MARKS[r["coined"]]
        mark = f' <span class="mark" title="{r["coined"]}">{mark}</span>' if mark else ""
        li = ' <span class="li" title="used in my LinkedIn post">in</span>' if r["linkedin"] else ""
        out.append(f"<tr><td>{html.escape(w)}{mark}</td>"
                   f"<td lang=\"sv\">{html.escape(r['swedish'])}{li}</td>"
                   f"<td class=\"note\">{html.escape(r['note'])}</td></tr>")
    out.append("</tbody></table></div>")
    return "\n".join(out)


def main():
    verbs, rows = load()
    working, done = verbs["working"], verbs["done"]
    invented = sum(1 for w in working + done if rows[w]["coined"] == "invented")
    verbed = sum(1 for w in working + done if rows[w]["coined"] == "verbed")

    page = f"""<!DOCTYPE html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Claude Code's spinner verbs, in Swedish – Workbench</title>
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
<h1>Claude Code's spinner verbs, in Swedish</h1>
<p class="lead">While Claude Code works, a word beside the spinner says what it is doing: <em>Ruminating</em>,
<em>Lollygagging</em>, <em>Schlepping</em>. When the turn ends, a past-tense word closes it: <em>Brewed for 2m 10s</em>.
Here is every word, with a Swedish translation. December 2026.</p>

<div class="stats">
<div><strong>{len(working)}</strong><span>working verbs</span></div>
<div><strong>{len(done)}</strong><span>done verbs</span></div>
<div><strong>{invented}</strong><span>invented words ✱</span></div>
<div><strong>{verbed}</strong><span>nouns made verbs °</span></div>
</div>

<p>The words come from the program itself, not from a fan site: Claude Code version <strong>{html.escape(verbs['version'])}</strong>,
the npm package <code>{html.escape(verbs['source'].removeprefix('npm '))}</code>, read {html.escape(verbs['extracted'])}.
The lists are <code>WORKING_VERBS</code> and <code>DONE_VERBS</code> in the binary.</p>

<p>The Swedish working verbs are in present tense, as in <span lang="sv"><em>Claude idisslar</em></span>.
The done verbs are in past tense. ✱ marks a word that is invented, ° a noun or adjective
turned into a verb. That classification is mine, not a dictionary's.
<span class="li">in</span> marks the eight words I used in a LinkedIn post.</p>

<h2>Working verbs: while Claude works</h2>
{table(working, rows)}

<h2>Done verbs: when a turn ends</h2>
{table(done, rows)}

<h2>How the list is kept up to date</h2>
<p>A GitHub Action runs every week. It reads the latest Claude Code version from npm, takes out the two lists
and compares them with the lists in the repo. If a word is added or removed, it opens an issue. I then translate
the new words and update the page.</p>
<p class="small">Source and scripts: <a href="{REPO}">spinner-verbs on GitHub</a>.
<a href="https://kerfors.github.io/">Kerstin Forsberg</a></p>
</main></body></html>
"""
    (HERE / "index.html").write_text(page, encoding="utf-8")
    print(f"index.html: {len(working)} + {len(done)} verbs")


if __name__ == "__main__":
    main()
