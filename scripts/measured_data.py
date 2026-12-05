#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Import real measured data with an explicit advisory fallback boundary.

Several tools (hrtf, device_response, accessibility, audibility) ship analytic
or typical curves because they have no measured data. This module is the single
import point for real measurements: it validates and normalises user-supplied
HRIR / device-response / audiogram files into a common JSON form, and clearly
labels any missing data as ADVISORY so a report never presents a synthetic curve
as if it were measured. It never fabricates a measurement.

Accepted inputs (JSON, or CSV with header row):
  hrir      : [{"azimuth": -30, "elevation": 0, "left": [...], "right": [...], "sr": 48000}]
  device    : [{"freq_hz": 100, "gain_db": -2.5}, ...]
  audiogram : [{"freq_hz": 250, "left_db": 20, "right_db": 25}, ...]

  python scripts/measured_data.py import --kind device --src device.csv --out device.json
  python scripts/measured_data.py status --out coverage.json

stdlib only.
"""

import argparse
import csv
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KINDS = ("hrir", "device", "audiogram")
FIELDS = {
    "hrir": (("azimuth", float), ("elevation", float), ("sr", int)),
    "device": (("freq_hz", float), ("gain_db", float)),
    "audiogram": (("freq_hz", float), ("left_db", float), ("right_db", float)),
}


def _read(src):
    if src.lower().endswith(".json"):
        with open(src, encoding="utf-8") as f:
            return json.load(f)
    with open(src, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _num(v, cast):
    try:
        return cast(v)
    except (TypeError, ValueError):
        return None


def import_data(kind, src):
    if kind not in KINDS:
        return {"ok": False, "error": "UNKNOWN_KIND", "available": list(KINDS)}
    if not os.path.isfile(src):
        return {"ok": False, "error": "NO_FILE", "path": os.path.abspath(src)}
    raw = _read(src)
    if not isinstance(raw, list) or not raw:
        return {"ok": False, "error": "EMPTY_DATA"}
    rows, problems = [], []
    required = FIELDS[kind]
    for i, rec in enumerate(raw):
        if not isinstance(rec, dict):
            problems.append("row %d not an object" % i)
            continue
        out = {}
        ok = True
        for key, cast in required:
            v = _num(rec.get(key), cast)
            if v is None or (isinstance(v, float) and not math.isfinite(v)):
                ok = False
                break
            out[key] = v
        if kind == "hrir":
            for ch in ("left", "right"):
                v = rec.get(ch)
                if isinstance(v, str):
                    try:
                        v = [float(x) for x in v.strip("[]").split(",") if x.strip()]
                    except ValueError:
                        v = None
                if not isinstance(v, list) or len(v) < 16:
                    ok = False
                    break
                out[ch] = [float(x) for x in v]
            if ok and len(out["left"]) != len(out["right"]):
                ok = False
                problems.append("row %d L/R length mismatch" % i)
        if ok:
            rows.append(out)
        else:
            problems.append("row %d missing/invalid fields" % i)
    if not rows:
        return {"ok": False, "error": "NO_VALID_ROWS", "problems": problems[:20],
                "expected_fields": [k for k, _ in required]}
    meta = {"kind": kind, "source": os.path.abspath(src), "rows": len(rows),
            "sha256": None, "provenance": "user-supplied measurement",
            "advisory": False}
    import hashlib
    h = hashlib.sha256()
    with open(src, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    meta["sha256"] = h.hexdigest()
    return {"ok": True, "meta": meta, "data": rows,
            "dropped_rows": len(raw) - len(rows), "problems": problems[:20]}


def status(base=None):
    base = base or HERE
    out = {}
    for kind in KINDS:
        path = os.path.join(base, "..", "library", "measured_%s.json" % kind)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            out[kind] = {"available": True, "path": os.path.abspath(path),
                         "rows": doc.get("meta", {}).get("rows"),
                         "source": doc.get("meta", {}).get("source")}
        else:
            out[kind] = {"available": False, "path": os.path.abspath(path),
                         "fallback": "ADVISORY analytic/typical curve — not a measurement"}
    return {"ok": True, "kinds": out,
            "hint": "import real measurements with the import command; "
                    "unavailable kinds stay advisory and must not be reported as measured"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    i = sub.add_parser("import")
    i.add_argument("--kind", choices=KINDS, required=True)
    i.add_argument("--src", required=True)
    i.add_argument("--out")
    s = sub.add_parser("status")
    s.add_argument("--base", default=HERE)
    s.add_argument("--out")
    args = ap.parse_args(argv)
    if args.cmd == "import":
        rep = import_data(args.kind, args.src)
        if rep.get("ok") and args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(rep, f, ensure_ascii=False, indent=2)
    elif args.cmd == "status":
        rep = status(args.base)
    else:
        ap.print_help()
        return 2
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.cmd != "import" or not args.out:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
