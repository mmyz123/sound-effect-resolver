#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plan relative loudness across game events so the hierarchy is readable.

`audio_post` normalises a single clip; this decides how loud each cue should
be relative to the others. Priority maps to a target LUFS band, current
loudness is measured, and each event gets a concrete gain change. It also
flags inversions where a low-priority cue is louder than a high-priority one
on the same bus.

  python scripts/gain_staging.py example
  python scripts/gain_staging.py plan events.json --root ./assets --out staging.json
  python scripts/gain_staging.py table staging.json --out staging.csv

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

import inspect_audio as IA  # noqa: E402


def _example():
    return {"name": "ui_hierarchy", "events": [
        {"id": "critical_alarm", "assets": ["alarm.wav"], "priority": 10, "bus": "ui"},
        {"id": "error", "assets": ["error.wav"], "priority": 8, "bus": "ui"},
        {"id": "confirm", "assets": ["confirm.wav"], "priority": 5, "bus": "ui"},
        {"id": "hover", "assets": ["hover.wav"], "priority": 1, "bus": "ui"},
    ]}


def target_lufs(priority, floor=-30.0, ceiling=-12.0):
    p = max(0.0, min(10.0, float(priority)))
    return round(floor + (ceiling - floor) * p / 10.0, 1)


def _resolve(root, asset):
    if os.path.isabs(asset) and os.path.isfile(asset):
        return asset
    for p in (os.path.join(root, asset), os.path.join(root, os.path.basename(asset))):
        if os.path.isfile(p):
            return p
    return None


def plan(ffmpeg, doc, root=".", floor=-30.0, ceiling=-12.0):
    events = doc.get("events") or []
    if not events:
        return {"ok": False, "error": "no events"}
    rows = []
    for ev in events:
        assets = ev.get("assets") or []
        path = _resolve(root, assets[0]) if assets else None
        current = None
        if path:
            f = IA.analyze(path, ffmpeg)
            current = f["lufs"]
        tgt = target_lufs(ev.get("priority", 5), floor, ceiling)
        delta = round(tgt - current, 2) if current is not None else None
        rows.append({"event": ev.get("id"), "bus": ev.get("bus", "master"),
                     "priority": ev.get("priority", 5),
                     "asset": path, "current_lufs": current,
                     "target_lufs": tgt, "gain_db": delta,
                     "note": None if current is not None else "cannot measure; assumed silence"})
    inversions = []
    buses = sorted({r["bus"] for r in rows})
    for bus in buses:
        group = [r for r in rows if r["bus"] == bus and r["current_lufs"] is not None]
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                if a["priority"] > b["priority"] and a["current_lufs"] < b["current_lufs"] - 1.5:
                    inversions.append({"bus": bus, "louder_low_priority": b["event"],
                                       "quieter_high_priority": a["event"],
                                       "gap_db": round(b["current_lufs"] - a["current_lufs"], 2)})
    return {"ok": True, "name": doc.get("name", "untitled"),
            "loudness_range": [floor, ceiling], "cues": len(rows),
            "inversion_count": len(inversions), "inversions": inversions,
            "rows": rows,
            "note": "LUFS on short clips is indicative; confirm on the target bus"}


def write_table(result, dst):
    if isinstance(result, str):
        with open(result, encoding="utf-8") as fh:
            result = json.load(fh)
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["event", "bus", "priority", "current_lufs", "target_lufs", "gain_db"])
        for r in result.get("rows", []):
            w.writerow([r["event"], r["bus"], r["priority"], r["current_lufs"],
                        r["target_lufs"], r["gain_db"]])
    return {"ok": True, "file": os.path.abspath(dst), "rows": len(result.get("rows", []))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("example", help="print an example event table")
    p = sub.add_parser("plan", help="plan per-event gain")
    p.add_argument("file")
    p.add_argument("--root", default=".")
    p.add_argument("--floor", type=float, default=-30.0)
    p.add_argument("--ceiling", type=float, default=-12.0)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--out")
    p = sub.add_parser("table", help="write staging CSV")
    p.add_argument("report")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "example":
        out = _example()
    elif a.cmd == "plan":
        with open(a.file, encoding="utf-8") as fh:
            doc = json.load(fh)
        out = plan(a.ffmpeg, doc, a.root, a.floor, a.ceiling)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    elif a.cmd == "table":
        out = write_table(a.report, a.out)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
