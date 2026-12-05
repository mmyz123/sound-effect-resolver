#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check that generated variations are different enough — but not too different.

`variation.py` produces N takes from one source so repeated triggers do not
sound like a loop. This audits the result: adjacent takes closer than 0.08
will sound identical (no anti-repetition benefit); takes above 0.6 no longer
sound like the same asset. Both ends are reported with concrete pairs.

  python scripts/variation_audit.py audit --dir ./click_vars
  python scripts/variation_audit.py audit a.wav b.wav c.wav --out audit.json
  python scripts/variation_audit.py table audit.json --out pairs.csv

ffmpeg + stdlib only.
"""

import argparse
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import discriminability as DS  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a")
TOO_CLOSE = 0.08
TOO_FAR = 0.60


def audit(ffmpeg, paths):
    if len(paths) < 2:
        return {"ok": False, "error": "need at least two variations"}
    pairs = []
    for i in range(len(paths)):
        for j in range(i + 1, len(paths)):
            d = DS.files(ffmpeg, paths[i], paths[j])
            v = d["components"]["distance"]
            verdict = "TOO_CLOSE" if v < TOO_CLOSE else \
                      "TOO_FAR" if v > TOO_FAR else "HEALTHY"
            pairs.append({"a": os.path.basename(paths[i]),
                          "b": os.path.basename(paths[j]),
                          "distance": v, "verdict": verdict,
                          "components": d["components"]})
    bad = [p for p in pairs if p["verdict"] != "HEALTHY"]
    too_close = [p for p in pairs if p["verdict"] == "TOO_CLOSE"]
    too_far = [p for p in pairs if p["verdict"] == "TOO_FAR"]
    advice = []
    if too_close:
        advice.append("widen pitch/gain ranges; %d pairs are effectively identical" %
                      len(too_close))
    if too_far:
        advice.append("narrow the variation preset; %d pairs no longer share identity" %
                      len(too_far))
    return {"ok": True, "variations": len(paths), "pairs": len(pairs),
            "healthy_pairs": len(pairs) - len(bad),
            "too_close": len(too_close), "too_far": len(too_far),
            "verdict": "PASS" if not bad else "REVISE",
            "advice": advice, "pair_rows": pairs,
            "thresholds": {"too_close_below": TOO_CLOSE, "too_far_above": TOO_FAR},
            "note": "perceptual proxy; a quick screen before listening"}


def write_table(result, dst):
    if isinstance(result, str):
        with open(result, encoding="utf-8") as fh:
            result = json.load(fh)
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["a", "b", "distance", "verdict",
                    "spectral", "temporal", "duration"])
        for p in result.get("pair_rows", []):
            c = p.get("components", {})
            w.writerow([p["a"], p["b"], p["distance"], p["verdict"],
                        c.get("spectral"), c.get("temporal"), c.get("duration")])
    return {"ok": True, "file": os.path.abspath(dst),
            "rows": len(result.get("pair_rows", []))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("audit", help="audit a variation set")
    p.add_argument("files", nargs="*")
    p.add_argument("--dir")
    p.add_argument("--out")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("table", help="write CSV of all pairs")
    p.add_argument("report")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "audit":
        files = list(a.files or [])
        if a.dir:
            for root, _d, names in os.walk(a.dir):
                for fn in sorted(names):
                    if fn.lower().endswith(AUDIO_EXT):
                        files.append(os.path.join(root, fn))
        out = audit(a.ffmpeg, sorted(set(files)))
        if a.out and out.get("ok"):
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    elif a.cmd == "table":
        out = write_table(a.report, a.out)
    else:
        ap.print_help()
        return 0
    brief = dict(out)
    brief.pop("pair_rows", None)
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
