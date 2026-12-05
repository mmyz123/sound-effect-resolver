#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Runtime PCM memory budget for a game event table.

File size is not what a game spends on audio at runtime: decoded PCM sits in
memory once per distinct sample, voices share it, and long beds should stream.
This tool reads an event table, measures each asset's decoded length and
reports resident memory by bus, over-budget events and concrete savings from
downsampling, streaming or pitch-variant consolidation.

  python scripts/memory_budget.py example
  python scripts/memory_budget.py analyse events.json --root ./assets --budget-kb 2048
  python scripts/memory_budget.py table report.json --out memory.csv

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
    return {"name": "demo_game", "events": [
        {"id": "step", "assets": ["step_01.wav", "step_02.wav", "step_03.wav"],
         "bus": "footsteps", "mode": "random", "max_voices": 4},
        {"id": "ambience", "assets": ["rain_loop.wav"], "bus": "ambience",
         "stream": True, "max_voices": 1},
        {"id": "confirm", "assets": ["ui_confirm.wav"], "bus": "ui", "max_voices": 1},
    ]}


def _resolve(root, asset):
    if os.path.isabs(asset) and os.path.isfile(asset):
        return asset
    for p in (os.path.join(root, asset), os.path.join(root, os.path.basename(asset))):
        if os.path.isfile(p):
            return p
    return None


def analyse(ffmpeg, doc, root=".", budget_kb=2048.0, bytes_per_sample=2,
            stream_buffer_kb=64.0):
    events = doc.get("events") or []
    if not events:
        return {"ok": False, "error": "no events"}
    rows, by_bus = [], {}
    for ev in events:
        assets = ev.get("assets") or []
        samples = []
        for asset in assets:
            path = _resolve(root, asset)
            if not path:
                continue
            try:
                sig, sr = IA.decode(ffmpeg, path, 48000)
                samples.append((asset, len(sig) / float(sr), sr))
            except Exception:
                continue
        stream = bool(ev.get("stream"))
        pcm_kb = 0.0
        for _name, dur, sr in samples:
            raw = dur * sr * bytes_per_sample / 1024.0
            pcm_kb += stream_buffer_kb if stream else raw
        bus = ev.get("bus", "master")
        by_bus[bus] = by_bus.get(bus, 0.0) + pcm_kb
        advice = []
        if stream:
            advice.append("streaming: only a %g KB buffer is resident" % stream_buffer_kb)
        else:
            longest = max((s[1] for s in samples), default=0.0)
            if longest > 1.5:
                advice.append("mark stream=True: %.1fs asset wastes %.0f KB" %
                              (longest, longest * 48000 * bytes_per_sample / 1024.0))
            if len(samples) > 2:
                saving = pcm_kb * (len(samples) - 1) / float(len(samples)) * 0.54
                advice.append("use one pitch-variant take: save ~%.0f KB" % saving)
            if pcm_kb > 256:
                advice.append("downsample to 22.05 kHz: save ~54%% (%.0f KB)" %
                              (pcm_kb * 0.54))
        rows.append({"event": ev.get("id"), "bus": bus, "assets": len(samples),
                     "voices": ev.get("max_voices", 1), "stream": stream,
                     "resident_kb": round(pcm_kb, 1),
                     "over_budget": pcm_kb > budget_kb,
                     "advice": advice})
    total = sum(r["resident_kb"] for r in rows)
    over = [r for r in rows if r["over_budget"]]
    return {"ok": True, "name": doc.get("name", "untitled"),
            "budget_kb": budget_kb, "events": len(rows),
            "total_resident_kb": round(total, 1),
            "headroom_kb": round(budget_kb - total, 1),
            "over_budget_events": [r["event"] for r in over],
            "verdict": "OK" if total <= budget_kb else "OVER_BUDGET",
            "by_bus": {k: round(v, 1) for k, v in sorted(by_bus.items())},
            "rows": rows,
            "note": "PCM residency estimate; actual middleware allocation may differ"}


def write_table(result, dst):
    if isinstance(result, str):
        with open(result, encoding="utf-8") as fh:
            result = json.load(fh)
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["event", "bus", "assets", "voices", "stream",
                    "resident_kb", "over_budget", "advice"])
        for r in result.get("rows", []):
            w.writerow([r["event"], r["bus"], r["assets"], r["voices"],
                        r["stream"], r["resident_kb"], r["over_budget"],
                        " ".join(r["advice"])])
    return {"ok": True, "file": os.path.abspath(dst), "rows": len(result.get("rows", []))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("example", help="print an example event table")
    p = sub.add_parser("analyse", help="estimate resident PCM memory")
    p.add_argument("file")
    p.add_argument("--root", default=".")
    p.add_argument("--budget-kb", type=float, default=2048.0)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--out")
    p = sub.add_parser("table", help="write a CSV budget table")
    p.add_argument("report")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "example":
        out = _example()
    elif a.cmd == "analyse":
        with open(a.file, encoding="utf-8") as fh:
            doc = json.load(fh)
        out = analyse(a.ffmpeg, doc, a.root, a.budget_kb)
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
