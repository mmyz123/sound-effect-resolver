"""Export cue timecodes to a production cue sheet (CSV and/or XML).

Standard CLI: cue_sheet.py CUES.json|CUES.csv --out cues.csv [--xml cues.xml]
              [--project NAME] [--license commercial_safe] [--source SOURCE]
              [--default-length-ms 500] [--fps 24]
Output: JSON on stdout. Timecodes use HH:MM:SS.mmm.
"""
import argparse
import csv
import hashlib
import json
import os
import xml.sax.saxutils as XU

import beat_grid as BG


def timecode(ms, fps=24.0):
    total = max(0.0, float(ms))
    h = int(total // 3600000)
    m = int(total % 3600000 // 60000)
    s = int(total % 60000 // 1000)
    milli = int(round(total % 1000))
    if milli >= 1000:
        s += 1
        milli = 0
    return "%02d:%02d:%02d.%03d" % (h, m, s, milli)


def build(rows, project="", license_name="", source="", default_ms=500.0, fps=24.0):
    out = []
    for i, r in enumerate(rows, 1):
        start = float(r["ms"])
        length = float(r.get("length_ms") or default_ms)
        out.append({
            "number": i,
            "id": r.get("id", str(i)),
            "in": timecode(start, fps),
            "out": timecode(start + length, fps),
            "start_ms": round(start, 2),
            "length_ms": round(length, 2),
            "description": r.get("description") or r.get("prompt") or r.get("id", ""),
            "source": r.get("source") or source,
            "license": r.get("license") or license_name,
            "notes": r.get("notes") or "",
            "gain_db": r.get("gain_db", ""),
        })
    return out


def write_csv(path, rows):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    fields = ["number", "id", "in", "out", "start_ms", "length_ms",
              "description", "source", "license", "notes", "gain_db"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})
    return os.path.abspath(path)


def write_xml(path, rows, project=""):
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<cueSheet project="%s" count="%d">' %
             (XU.quoteattr(project), len(rows))]
    for r in rows:
        parts.append('  <cue number="%d" id="%s">' %
                     (r["number"], XU.quoteattr(str(r["id"]))))
        for k in ("in", "out", "start_ms", "length_ms", "description",
                  "source", "license", "notes", "gain_db"):
            parts.append("    <%s>%s</%s>" %
                         (k, XU.escape(str(r.get(k, ""))), k))
        parts.append("  </cue>")
    parts.append("</cueSheet>")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts) + "\n")
    return os.path.abspath(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cues", nargs="?")
    ap.add_argument("--out", required=True)
    ap.add_argument("--xml")
    ap.add_argument("--project", default="")
    ap.add_argument("--license", dest="license_name", default="")
    ap.add_argument("--source", default="")
    ap.add_argument("--default-length-ms", type=float, default=500.0)
    ap.add_argument("--fps", type=float, default=24.0)
    a = ap.parse_args(argv)
    raw = BG.load_cues(a.cues)
    rows = build(raw, a.project, a.license_name, a.source,
                 a.default_length_ms, a.fps)
    csv_path = write_csv(a.out, rows)
    rep = {"ok": True, "csv": csv_path, "rows": len(rows),
           "first": rows[0] if rows else None,
           "sha256": hashlib.sha256(open(csv_path, "rb").read()).hexdigest()[:16]}
    if a.xml:
        rep["xml"] = write_xml(a.xml, rows, a.project)
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
