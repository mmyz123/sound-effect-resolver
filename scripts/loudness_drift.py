#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Track LUFS drift across revisions of a sound pack.

A pack can pass every per-file gate yet slowly get louder revision after
revision ("loudness creep"). This compares two directories of delivery WAVs by
id, measures each file's LUFS with ffmpeg loudnorm, and reports per-cue and
aggregate drift with a configurable alarm threshold.

  python scripts/loudness_drift.py old/ new/ --threshold 1.0 --out drift.json
  python scripts/loudness_drift.py old/ new/ --csv drift.csv

ffmpeg required; stdlib otherwise.
"""

import argparse
import csv
import json
import math
import os
import re
import subprocess


def lufs(path, ffmpeg="ffmpeg"):
    p = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", path,
                        "-af", "loudnorm=I=-18:TP=-1.5:LRA=11:print_format=json",
                        "-f", "null", "-"], capture_output=True, text=True)
    m = re.findall(r'"input_i"\s*:\s*"(-?[0-9.]+|-[Ii][Nn][Ff](?:[Ii][Nn][Ii][Tt][Yy])?)"',
                   p.stderr)
    if not m:
        return None
    raw = m[-1].lower()
    if raw.startswith("-inf"):
        return -120.0
    try:
        return float(raw)
    except ValueError:
        return -120.0


def _files(d):
    out = {}
    for fn in sorted(os.listdir(d)):
        if fn.lower().endswith((".wav", ".ogg", ".mp3", ".flac")):
            out[os.path.splitext(fn)[0]] = os.path.join(d, fn)
    return out


def compare(old_dir, new_dir, ffmpeg="ffmpeg", threshold=1.0):
    a, b = _files(old_dir), _files(new_dir)
    common = sorted(set(a) & set(b))
    rows = []
    for key in common:
        la, lb = lufs(a[key], ffmpeg), lufs(b[key], ffmpeg)
        if la is None or lb is None:
            continue
        drift = lb - la
        rows.append({"id": key, "old_lufs": round(la, 2),
                     "new_lufs": round(lb, 2), "drift_db": round(drift, 2),
                     "alarm": abs(drift) > threshold})
    alarms = [r for r in rows if r["alarm"]]
    if rows:
        mean = sum(r["drift_db"] for r in rows) / len(rows)
        power_a = sum(10 ** (r["old_lufs"] / 10) for r in rows)
        power_b = sum(10 ** (r["new_lufs"] / 10) for r in rows)
        agg = 10 * math.log10(power_b) - 10 * math.log10(power_a)
    else:
        mean = agg = 0.0
    return {"ok": True, "compared": len(rows),
            "added": sorted(set(b) - set(a)), "removed": sorted(set(a) - set(b)),
            "mean_drift_db": round(mean, 2), "aggregate_drift_db": round(agg, 2),
            "alarms": len(alarms), "threshold_db": threshold,
            "verdict": "CREEP" if abs(agg) > threshold or alarms else "STABLE",
            "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("old_dir")
    ap.add_argument("new_dir")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--threshold", type=float, default=1.0)
    ap.add_argument("--out")
    ap.add_argument("--csv")
    a = ap.parse_args(argv)
    res = compare(a.old_dir, a.new_dir, a.ffmpeg, a.threshold)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["report"] = os.path.abspath(a.out)
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["id", "old_lufs", "new_lufs", "drift_db", "alarm"])
            for r in res["rows"]:
                w.writerow([r["id"], r["old_lufs"], r["new_lufs"],
                            r["drift_db"], r["alarm"]])
        res["csv"] = os.path.abspath(a.csv)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
