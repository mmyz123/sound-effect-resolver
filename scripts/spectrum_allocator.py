#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plan non-competing frequency slots for a set of sound cues.

`discriminability` tells you after the fact that two cues sound alike. This
does the reverse: given a cue list with priorities and co-trigger groups, it
assigns each cue a primary Bark region so the important ones stay audible
when several fire at once. Allocation is greedy by priority with a cost that
penalises collisions with co-triggered cues and drifting from the cue's
natural spectral centre.

  python scripts/spectrum_allocator.py example
  python scripts/spectrum_allocator.py allocate cues.json --out plan.json
  python scripts/spectrum_allocator.py report plan.json

stdlib only.
"""

import argparse
import json
import os
import sys

SLOTS = [
    {"id": "sub", "low_hz": 20, "high_hz": 120, "centre": 70, "use": "weight / impact"},
    {"id": "low", "low_hz": 120, "high_hz": 500, "centre": 300, "use": "body / warmth"},
    {"id": "mid", "low_hz": 500, "high_hz": 2000, "centre": 1100, "use": "presence / formant"},
    {"id": "high", "low_hz": 2000, "high_hz": 6000, "centre": 3800, "use": "attack / click"},
    {"id": "air", "low_hz": 6000, "high_hz": 20000, "centre": 9000, "use": "sparkle / air"},
]


def _example():
    return {"name": "ui_cue_set", "cues": [
        {"id": "confirm", "priority": 9, "natural_centroid_hz": 3200,
         "co_trigger": ["error"]},
        {"id": "error", "priority": 8, "natural_centroid_hz": 900,
         "co_trigger": ["confirm"]},
        {"id": "hover", "priority": 2, "natural_centroid_hz": 5200,
         "co_trigger": ["confirm", "error", "total"]},
        {"id": "total", "priority": 6, "natural_centroid_hz": 220,
         "co_trigger": ["hover"]},
        {"id": "coin", "priority": 5, "natural_centroid_hz": 4200,
         "co_trigger": []},
    ]}


def _logdist(a, b):
    import math
    return abs(math.log2(max(1.0, a) / max(1.0, b)))


def allocate(doc):
    cues = doc.get("cues") or []
    if not cues:
        return {"ok": False, "error": "no cues"}
    by_id = {c["id"]: c for c in cues}
    ordered = sorted(cues, key=lambda c: -float(c.get("priority", 5)))
    assigned = {}
    for cue in ordered:
        cid = cue["id"]
        peers = set(cue.get("co_trigger") or []) & set(by_id)
        nat = float(cue.get("natural_centroid_hz", 1000))
        costs = []
        for slot in SLOTS:
            collision = sum(1 for p in peers
                            if assigned.get(p, {}).get("slot") == slot["id"])
            drift = _logdist(nat, slot["centre"])
            # Collision dominates; a high-priority cue tolerates less of it.
            priority_w = 1.0 + float(cue.get("priority", 5)) / 10.0
            cost = 4.0 * collision * priority_w + drift
            costs.append((cost, slot["id"], collision, drift))
        costs.sort()
        assigned[cid] = {"slot": costs[0][1], "collisions": costs[0][2],
                         "octave_shift": round(costs[0][3], 3)}
    rows = []
    for c in cues:
        cid = c["id"]
        a = assigned[cid]
        slot = next(s for s in SLOTS if s["id"] == a["slot"])
        peers = [p for p in (c.get("co_trigger") or []) if assigned.get(p, {}).get("slot") == a["slot"]]
        direction = ("raise" if slot["centre"] > float(c.get("natural_centroid_hz", 1000))
                     else "lower")
        rows.append({"id": cid, "priority": c.get("priority", 5),
                     "natural_centroid_hz": c.get("natural_centroid_hz"),
                     "target_slot": a["slot"], "target_hz": [slot["low_hz"], slot["high_hz"]],
                     "role": slot["use"], "octave_shift": a["octave_shift"],
                     "suggestion": "%s spectral centre toward %d-%d Hz" %
                                   (direction, slot["low_hz"], slot["high_hz"]),
                     "remaining_collisions": peers})
    collisions = sum(len(r["remaining_collisions"]) for r in rows)
    slot_use = {s["id"]: sum(1 for r in rows if r["target_slot"] == s["id"]) for s in SLOTS}
    return {"ok": True, "name": doc.get("name", "untitled"),
            "cue_count": len(rows), "slots": SLOTS, "rows": rows,
            "collision_count": collisions, "slot_usage": slot_use,
            "verdict": "CLEAN" if collisions == 0 else "OVERLAP",
            "note": "greedy priority allocation; verify by ear in the final mix"}


def report(result, dst):
    if isinstance(result, str):
        with open(result, encoding="utf-8") as fh:
            result = json.load(fh)
    lines = ["# Spectrum allocation — %s" % result.get("name"),
             "", "Verdict: **%s** (%d residual collisions)" %
             (result.get("verdict"), result.get("collision_count", 0)), "",
             "| cue | priority | target band | role | suggestion |",
             "|---|---:|---|---|---|"]
    for r in result.get("rows", []):
        lines.append("| %s | %s | %s (%d-%d Hz) | %s | %s |" %
                     (r["id"], r["priority"], r["target_slot"],
                      r["target_hz"][0], r["target_hz"][1], r["role"],
                      r["suggestion"]))
    text = "\n".join(lines) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(text)
    return {"ok": True, "file": os.path.abspath(dst), "lines": len(lines)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("example", help="print an example cue set")
    p = sub.add_parser("allocate", help="allocate frequency slots")
    p.add_argument("file")
    p.add_argument("--out")
    p = sub.add_parser("report", help="render a markdown allocation table")
    p.add_argument("plan")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "example":
        out = _example()
    elif a.cmd == "allocate":
        with open(a.file, encoding="utf-8") as fh:
            doc = json.load(fh)
        out = allocate(doc)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    elif a.cmd == "report":
        out = report(a.plan, a.out)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
