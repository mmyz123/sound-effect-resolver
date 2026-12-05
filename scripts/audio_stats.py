#!/usr/bin/env python3
"""Batch acoustic statistics with distribution summaries and outlier detection."""
import argparse
import csv
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac")
METRICS = ("duration_ms", "peak_dbfs", "rms_dbfs", "crest_factor_db",
           "spectral_centroid_hz", "spectral_flatness", "lufs", "true_peak_dbtp")


def collect(paths, ffmpeg="ffmpeg"):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for fn in sorted(names):
                    if fn.lower().endswith(AUDIO_EXT):
                        files.append(os.path.join(root, fn))
        elif os.path.isfile(p):
            files.append(p)
    rows = []
    for path in files:
        try:
            f = IA.analyze(path, ffmpeg)
            row = {"file": os.path.abspath(path), "name": os.path.basename(path)}
            for key in METRICS:
                row[key] = f.get(key)
            row["flags"] = f.get("flags", [])
            rows.append(row)
        except Exception as exc:  # noqa: BLE001
            rows.append({"file": os.path.abspath(path), "name": os.path.basename(path),
                         "error": str(exc)})
    return rows


def summarise(rows, z_threshold=2.0):
    valid = [r for r in rows if "error" not in r]
    stats, outliers = {}, []
    for key in METRICS:
        vals = [r[key] for r in valid if isinstance(r.get(key), (int, float))]
        if not vals:
            stats[key] = None
            continue
        mean = float(np.mean(vals))
        sd = float(np.std(vals))
        stats[key] = {"count": len(vals), "mean": round(mean, 3),
                      "median": round(float(np.median(vals)), 3),
                      "stdev": round(sd, 3),
                      "min": round(float(np.min(vals)), 3),
                      "max": round(float(np.max(vals)), 3)}
        for r in valid:
            v = r.get(key)
            if isinstance(v, (int, float)) and sd > 1e-9 and abs(v - mean) / sd > z_threshold:
                outliers.append({"file": r["file"], "metric": key, "value": v,
                                 "z_score": round((v - mean) / sd, 2)})
    flagged = [{"file": r["file"], "flags": r["flags"]} for r in valid if r.get("flags")]
    failed = [r for r in rows if "error" in r]
    return {"ok": True, "files": len(rows), "analysed": len(valid),
            "failed": len(failed), "errors": failed[:20],
            "stats": stats, "outliers": outliers[:50], "flagged": flagged[:50],
            "z_threshold": z_threshold,
            "verdict": "FAIL" if failed else "WARN" if flagged or outliers else "PASS"}


def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["name"] + list(METRICS) + ["flags"])
        for r in rows:
            w.writerow([r["name"]] + [r.get(k, "") for k in METRICS] +
                       ["|".join(r.get("flags", []))])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--csv")
    ap.add_argument("--json-out")
    ap.add_argument("--z", type=float, default=2.0)
    a = ap.parse_args(argv)
    rows = collect(a.paths, a.ffmpeg)
    rep = summarise(rows, a.z)
    rep["rows"] = rows
    if a.csv:
        write_csv(rows, a.csv)
        rep["csv"] = os.path.abspath(a.csv)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
