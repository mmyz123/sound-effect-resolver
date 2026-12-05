#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn a semantic audio diff into a human-readable release changelog.

`semantic_diff` tells you what changed in measurements; this turns those
measurements into a Markdown note a producer or QA lead can actually read,
grouped by added / removed / changed with the loudest changes first.

  python scripts/changelog.py write diff.json --out CHANGELOG.md
  python scripts/changelog.py from-dirs old_pack/ new_pack/ --out CHANGELOG.md

ffmpeg + stdlib only.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import semantic_diff as SD  # noqa: E402


def render(result, title="Sound pack changes"):
    if isinstance(result, str):
        with open(result, encoding="utf-8") as fh:
            result = json.load(fh)
    lines = ["# %s" % title, ""]
    summary = result.get("summary")
    if summary:
        lines.append(summary if isinstance(summary, str) else json.dumps(summary))
        lines.append("")
    added = result.get("added") or []
    removed = result.get("removed") or []
    changed = result.get("diffs") or result.get("changed") or []
    if added:
        lines += ["## Added", ""] + ["- `%s`" % a for a in added] + [""]
    if removed:
        lines += ["## Removed", ""] + ["- `%s`" % r for r in removed] + [""]
    if changed:
        lines += ["## Changed", "",
                  "| clip | change |", "|---|---|"]
        for d in changed:
            desc = d.get("description") or d.get("summary") or \
                   ", ".join("%s %s" % (k, v) for k, v in d.items()
                             if k not in ("file", "changed", "description", "summary"))
            lines.append("| `%s` | %s |" % (d.get("file", "?"),
                                            str(desc).replace("|", "/")))
        lines.append("")
    if not (added or removed or changed):
        lines += ["No material changes.", ""]
    return "\n".join(lines)


def write(result, dst, title="Sound pack changes"):
    text = render(result, title)
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(text)
    return {"ok": True, "file": os.path.abspath(dst),
            "chars": len(text), "lines": text.count("\n") + 1}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("write", help="write a changelog from a diff report")
    p.add_argument("diff")
    p.add_argument("--out", required=True)
    p.add_argument("--title", default="Sound pack changes")
    p = sub.add_parser("from-dirs", help="diff two directories and write a changelog")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--out", required=True)
    p.add_argument("--title", default="Sound pack changes")
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "write":
        out = write(a.diff, a.out, a.title)
    elif a.cmd == "from-dirs":
        d = SD.pack_diff(a.old, a.new, a.ffmpeg)
        out = write(d, a.out, a.title)
        out["summary"] = d.get("summary")
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
