#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Predict which game sound effects collide when they fire together.

Event tables say when sounds trigger and how loud they may be; they do not say
what happens when three footsteps, an explosion and a UI confirm land on the
same frame. This tool groups co-triggered events, sums their audio, measures
peak/clipping, computes Bark-band masking of each cue by the others, and
checks voice and priority budgets. It is a pre-integration risk report, not a
substitute for listening in the target middleware.

  python scripts/collision_analysis.py example
  python scripts/collision_analysis.py analyse events.json --root ./assets
  python scripts/collision_analysis.py table report.json --out risks.csv

ffmpeg + numpy + stdlib only.
"""

import argparse
import csv
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import inspect_audio as IA  # noqa: E402
import audibility as AU  # noqa: E402

SR = 48000


def _example():
    return {
        "schema": "sfx.game-events.v1",
        "name": "combat_collision",
        "states": [{"id": "idle", "entry": True}, {"id": "fight"}],
        "transitions": [
            {"from": "idle", "to": "fight", "trigger": "attack", "event": "swing"},
            {"from": "idle", "to": "fight", "trigger": "attack", "event": "grunt"},
            {"from": "idle", "to": "fight", "trigger": "attack", "event": "footstep"},
        ],
        "events": [
            {"id": "swing", "assets": ["swing.wav"], "priority": 4,
             "bus": "weapons", "max_voices": 2},
            {"id": "grunt", "assets": ["grunt.wav"], "priority": 4,
             "bus": "voices", "max_voices": 2},
            {"id": "footstep", "assets": ["footstep.wav"], "priority": 2,
             "bus": "footsteps", "max_voices": 4},
        ],
    }


def _resolve(root, asset):
    if os.path.isabs(asset) and os.path.isfile(asset):
        return asset
    candidates = [os.path.join(root, asset),
                  os.path.join(root, os.path.basename(asset))]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return None


def _audible_fraction(sig_e, mask_e, spread):
    """Fraction of a cue's energy whose band sticks out above the maskers."""
    masked = AU._masked_energy(mask_e, spread)
    snr = 10.0 * np.log10(sig_e + 1e-12) - 10.0 * np.log10(masked + 1e-12)
    s = sig_e.sum(axis=0)
    active = s > max(1e-12, float(np.max(s)) * 1e-4)
    if not np.any(active):
        return 0.0, 0.0
    w = sig_e[:, active]
    v = snr[:, active]
    frac = float(np.sum(w * (v > 0)) / max(1e-12, np.sum(w)))
    return frac, round(float(np.median(v)), 2)


def _groups_from(doc):
    events = {e["id"]: e for e in doc.get("events", [])}
    groups = []
    for g in doc.get("collision_groups", []):
        ids = [x for x in g.get("events", []) if x in events]
        if len(ids) > 1:
            groups.append({"trigger": g.get("trigger", "custom"), "events": ids})
    by_trigger = {}
    for t in doc.get("transitions", []):
        if t.get("event") in events:
            by_trigger.setdefault(t.get("trigger", "?"), []).append(t["event"])
    seen = {tuple(sorted(g["events"])) for g in groups}
    for trig, ids in by_trigger.items():
        uniq = sorted(set(ids))
        if len(uniq) > 1 and tuple(uniq) not in seen:
            groups.append({"trigger": trig, "events": uniq})
    if not groups and len(events) > 1:
        groups.append({"trigger": "all_events_worst_case", "events": sorted(events)})
    return events, groups


def analyse(ffmpeg, doc, root=".", voice_budget=16):
    """Analyse every co-triggered event group for collision risks."""
    events, groups = _groups_from(doc)
    if not groups:
        return {"ok": True, "group_count": 0, "rows": [],
                "note": "no co-triggered events declared"}
    groups_b = AU._bands(SR)
    spread = AU._spread_matrix()
    rows = []
    for g in groups:
        clips = []
        for eid in g["events"]:
            ev = events[eid]
            assets = ev.get("assets") or []
            if not assets:
                continue
            path = _resolve(root, assets[0])
            if not path:
                continue
            sig, sr = IA.decode(ffmpeg, path, SR)
            clips.append({"id": eid, "event": ev, "x": np.asarray(sig, dtype=np.float64),
                          "path": path})
        if len(clips) < 2:
            rows.append({"trigger": g["trigger"], "events": g["events"],
                         "risk": [], "note": "fewer than two resolvable assets"})
            continue
        n = max(len(c["x"]) for c in clips)
        aligned = [np.pad(c["x"], (0, n - len(c["x"]))) for c in clips]
        mix = np.sum(aligned, axis=0)
        peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
        peak_db = 20.0 * math.log10(max(1e-9, peak))
        energies = [AU._stft_bands(x, SR, groups_b) for x in aligned]
        audible = []
        for i, c in enumerate(clips):
            mask_e = np.sum([energies[j] for j in range(len(clips)) if j != i], axis=0)
            frac, med = _audible_fraction(energies[i], mask_e, spread)
            audible.append({"event": c["id"], "audible_fraction": round(frac, 3),
                            "median_snr_db": med})
        voices = sum(int(c["event"].get("max_voices", 1)) for c in clips)
        priorities = [c["event"].get("priority", 0) for c in clips]
        risks = []
        advice = []
        if peak_db > -1.0:
            risks.append("CLIP_RISK")
            advice.append("reduce bus gain by %.1f dB or enable a limiter" %
                          min(24.0, -1.0 - peak_db))
        buried = [a["event"] for a in audible if a["audible_fraction"] < 0.35]
        if buried:
            risks.append("MASKED_CUE")
            advice.append("duck or raise priority of: " + ", ".join(buried))
        if voices > voice_budget:
            risks.append("VOICE_OVERFLOW")
            advice.append("%d voices requested vs budget %d" % (voices, voice_budget))
        if len(set(priorities)) < len(priorities):
            risks.append("PRIORITY_TIE")
            advice.append("assign distinct priorities so middleware can arbitrate")
        rows.append({"trigger": g["trigger"], "events": g["events"],
                     "clips": [c["path"] for c in clips],
                     "mix_peak_dbfs": round(peak_db, 2),
                     "total_voices": voices, "priorities": priorities,
                     "audibility": audible, "risk": risks, "advice": advice,
                     "verdict": "RISK" if risks else "OK"})
    risky = [r for r in rows if r.get("verdict") == "RISK"]
    all_risks = sorted({k for r in risky for k in r.get("risk", [])})
    return {"ok": True, "group_count": len(rows), "risky_groups": len(risky),
            "risk_types": all_risks, "rows": rows,
            "note": "predictive co-trigger analysis; verify in target middleware"}


def write_table(report, dst):
    if isinstance(report, str):
        with open(report, encoding="utf-8") as fh:
            report = json.load(fh)
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["trigger", "events", "mix_peak_dbfs", "voices",
                    "risks", "verdict", "advice"])
        for r in report.get("rows", []):
            w.writerow([r.get("trigger"), "|".join(r.get("events", [])),
                        r.get("mix_peak_dbfs"), r.get("total_voices"),
                        "|".join(r.get("risk", [])), r.get("verdict"),
                        " ".join(r.get("advice", []))])
    return {"ok": True, "file": os.path.abspath(dst),
            "rows": len(report.get("rows", []))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("example", help="print an example event graph")
    p = sub.add_parser("analyse", help="analyse co-triggered events")
    p.add_argument("file")
    p.add_argument("--root", default=".")
    p.add_argument("--voice-budget", type=int, default=16)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--out")
    p = sub.add_parser("table", help="write a CSV risk table")
    p.add_argument("report")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "example":
        out = _example()
    elif a.cmd == "analyse":
        with open(a.file, encoding="utf-8") as fh:
            doc = json.load(fh)
        out = analyse(a.ffmpeg, doc, a.root, a.voice_budget)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
            out["report"] = os.path.abspath(a.out)
    elif a.cmd == "table":
        out = write_table(a.report, a.out)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
