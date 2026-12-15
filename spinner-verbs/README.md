# Claude Code's spinner verbs, in Swedish

A Workbench project from December 2026. The words Claude Code shows beside the spinner while it
works (`WORKING_VERBS`) and when a turn ends (`DONE_VERBS`), with Swedish translations.

The source is the program itself: the npm package `@anthropic-ai/claude-code-linux-x64`, which holds
the native binary (the main package `@anthropic-ai/claude-code` is only a wrapper). Not the fan site
verbs-of-claude.pages.dev, which loads its list with JavaScript and has no version.

## Files

| File | Content |
| --- | --- |
| `verbs.json` | The two lists as extracted, with version and date. Written by `extract_verbs.py`, not by hand. |
| `translations.csv` | My translations: `english`, `swedish`, `coined` (`invented`, `verbed` or empty), `linkedin`, `note`. |
| `extract_verbs.py` | Downloads the package from npm and reads the lists out of the binary. Standard library only. |
| `build_page.py` | Builds `index.html` from the two files above. |

## Update

    python extract_verbs.py            # latest version → verbs.json
    python extract_verbs.py --check    # compare only, exit 10 on change
    python build_page.py               # stops if a word has no translation

The minified variable names change between builds, so the script finds the arrays through the export
line `DONE_VERBS:()=>…,WORKING_VERBS:()=>…`. If that line is missing, the script stops with an error.

## Frozen at 2.1.337

From 2.1.339 (7 December 2026) the binary holds Bun bytecode (`// @bun @bytecode`) instead of the
JavaScript source. The words are still in it, but spread over a shared string pool, not as two arrays.
`extract_verbs.py` therefore works up to 2.1.337 only. The weekly GitHub Action that compared the lists
was removed on 15 December 2026, after its first failed run.
