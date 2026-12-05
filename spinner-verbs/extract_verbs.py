"""Extract Claude Code's spinner verbs from the npm package.

The words sit in the native binary of @anthropic-ai/claude-code-linux-x64
(the main package @anthropic-ai/claude-code is only a wrapper). The module
that holds them exports DONE_VERBS and WORKING_VERBS; the minified variable
names change between builds, so they are read from the export line.

Usage:
    python extract_verbs.py                     # latest version, write verbs.json
    python extract_verbs.py --check             # latest version, compare with verbs.json
    python extract_verbs.py --version 2.1.337   # a given version
    python extract_verbs.py --tarball x.tgz     # a downloaded tarball

--check writes nothing to verbs.json. It prints a Markdown report and exits
with 0 (no change) or 10 (change). Any other failure is an error.
"""

import argparse
import io
import json
import re
import sys
import tarfile
import urllib.request
from datetime import date
from pathlib import Path

REGISTRY = "https://registry.npmjs.org"
MAIN_PACKAGE = "@anthropic-ai/claude-code"
BINARY_PACKAGE = "@anthropic-ai/claude-code-linux-x64"
HERE = Path(__file__).resolve().parent
VERBS_FILE = HERE / "verbs.json"
CHANGED = 10


def fetch(url):
    with urllib.request.urlopen(url, timeout=300) as response:
        return response.read()


def latest_version():
    data = json.loads(fetch(f"{REGISTRY}/{MAIN_PACKAGE}/latest"))
    return data["version"]


def download_tarball(version):
    meta = json.loads(fetch(f"{REGISTRY}/{BINARY_PACKAGE}/{version}"))
    return fetch(meta["dist"]["tarball"])


def read_binary(tarball_bytes):
    with tarfile.open(fileobj=io.BytesIO(tarball_bytes), mode="r:gz") as tar:
        return tar.extractfile("package/claude").read()


def js_string(raw):
    """Decode the body of a double-quoted JS string literal."""
    def unescape(m):
        esc = m.group(1)
        if esc[0] == "x":
            return chr(int(esc[1:], 16))
        if esc[0] == "u":
            return chr(int(esc[1:], 16))
        return esc
    return re.sub(r"\\(x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|.)", unescape, raw)


def js_array(binary, name, start):
    pattern = re.compile(rb"\b" + re.escape(name) + rb"=\[([^\]]*)\]")
    m = pattern.search(binary, start)
    if m is None:
        m = pattern.search(binary)
    if m is None:
        sys.exit(f"Array {name.decode()} not found")
    body = m.group(1).decode("latin-1")
    items = re.findall(r'"((?:[^"\\]|\\.)*)"', body)
    return [js_string(item) for item in items]


def extract(binary):
    exports = list(re.finditer(rb"DONE_VERBS:\(\)=>([\w$]+),WORKING_VERBS:\(\)=>([\w$]+)", binary))
    if len(exports) != 1:
        sys.exit(f"Expected one DONE_VERBS/WORKING_VERBS export, found {len(exports)}")
    m = exports[0]
    done = js_array(binary, m.group(1), m.end())
    working = js_array(binary, m.group(2), m.end())
    version = re.search(rb"// Version: (\d+\.\d+\.\d+)", binary)
    return working, done, version.group(1).decode() if version else None


def report(old, new):
    lines = [f"Claude Code {old['version']} → {new['version']}", ""]
    changed = False
    for key, label in (("working", "WORKING_VERBS"), ("done", "DONE_VERBS")):
        added = [w for w in new[key] if w not in old[key]]
        removed = [w for w in old[key] if w not in new[key]]
        lines.append(f"## {label}: {len(old[key])} → {len(new[key])}")
        lines.append("")
        if added:
            changed = True
            lines.append("New: " + ", ".join(added))
        if removed:
            changed = True
            lines.append("Removed: " + ", ".join(removed))
        if not added and not removed:
            lines.append("No change.")
        lines.append("")
    return changed, "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version")
    parser.add_argument("--tarball")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    if args.tarball:
        tarball = Path(args.tarball).read_bytes()
    else:
        version = args.version or latest_version()
        tarball = download_tarball(version)

    working, done, binary_version = extract(read_binary(tarball))
    if args.version and binary_version != args.version:
        sys.exit(f"Asked for {args.version}, binary says {binary_version}")

    new = {
        "source": f"npm {BINARY_PACKAGE}",
        "version": binary_version,
        "extracted": date.today().isoformat(),
        "working": working,
        "done": done,
    }

    if args.check:
        old = json.loads(VERBS_FILE.read_text(encoding="utf-8"))
        changed, text = report(old, new)
        print(text)
        sys.exit(CHANGED if changed else 0)

    VERBS_FILE.write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{binary_version}: {len(working)} working verbs, {len(done)} done verbs → {VERBS_FILE.name}")


if __name__ == "__main__":
    main()
