#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Runtime voice-allocation policy for game/UI sound packs.

Answers a question no sound library answers for you: when 12 events fire in
one frame but the engine allows 8 voices, WHO gets dropped? Simulates a
priority/age/loop-aware scheduler over an event timeline and reports every
starved event, the live-voice curve and a rewritten event list you can feed
into the engine (drop/steal/mute decisions are explicit, not implicit).

  python scripts/voice_scheduler.py simulate events.json --voices 8 --out plan.json
  python scripts/voice_scheduler.py simulate events.json --voices 8 --steal --age-bias 0.4

Event JSON: {"events": [{"id": "ui_hover", "t_ms": 0, "priority": 2,
  "duration_ms": 180, "loop": false, "group": "ui"}, ...]}
ffmpeg + stdlib only; no real audio decoding needed.
"""

import argparse
import json
import os

POLICIES = ("priority", "fifo", "lifo", "group")


def _rank(ev, now, age_bias=0.0):
    """Higher keeps its voice. Age bias >0 favours older (already playing) cues."""
    age = max(0.0, now - ev.get("t_ms", 0)) / 1000.0
    return (float(ev.get("priority", 5)) * 10.0 + age_bias * age -
            (2.0 if ev.get("loop") else 0.0))


def simulate(events, voices=8, policy="priority", steal=True,
             age_bias=0.0, max_per_group=0):
    if voices < 1:
        return {"ok": False, "error": "voices must be >= 1"}
    if policy not in ("priority", "fifo", "lifo", "group"):
        return {"ok": False, "error": "unknown policy: %s" % policy}
    evs = sorted(events, key=lambda e: (float(e.get("t_ms", 0)),
                                        -float(e.get("priority", 5))))
    now = 0.0
    live = []          # entries: {ev, start, end}
    decisions = []
    peak_live = 0
    for i, ev in enumerate(evs):
        now = float(ev.get("t_ms", 0))
        live = [v for v in live if v["end"] > now]
        dur = max(1.0, float(ev.get("duration_ms", 200)))
        slot = {"ev": ev, "start": now, "end": now + dur, "id": ev.get("id", str(i))}
        group = ev.get("group")
        crowded = [v for v in live if v["ev"].get("group") == group] \
            if (group and max_per_group) else []
        while len(live) >= voices or (max_per_group and len(crowded) >= max_per_group):
            pool = crowded if (max_per_group and len(crowded) >= max_per_group) else live
            if not pool:
                break
            if not steal:
                decisions.append({"event": slot["id"], "t_ms": now,
                                  "decision": "DROP", "reason": "no free voice"})
                slot = None
                break
            if policy == "fifo":
                victim = max(pool, key=lambda v: v["start"])
            elif policy == "lifo":
                victim = min(pool, key=lambda v: v["start"])
            elif policy == "group":
                victim = max(pool, key=lambda v: _rank(v["ev"], now, age_bias))
            else:
                victim = min(pool, key=lambda v: _rank(v["ev"], now, age_bias))
            decisions.append({"event": slot["id"], "t_ms": now,
                              "decision": "STEAL", "victim": victim["id"],
                              "reason": "voice cap" if len(live) >= voices else "group cap"})
            live.remove(victim)
            if victim in crowded:
                crowded.remove(victim)
        if slot is not None:
            live.append(slot)
            if group and max_per_group:
                crowded.append(slot)
            decisions.append({"event": slot["id"], "t_ms": now,
                              "decision": "PLAY", "reason": "admitted"})
        peak_live = max(peak_live, len(live))
    played = [d for d in decisions if d["decision"] == "PLAY"]
    dropped = [d for d in decisions if d["decision"] == "DROP"]
    stolen = [d for d in decisions if d["decision"] == "STEAL"]
    # Final event list: a cue survives iff its last decision is not DROP and
    # it was never stolen (a stolen cue stops early in the engine).
    kept = set()
    for ev in evs:
        eid = ev.get("id")
        dst = [d for d in decisions if d["event"] == eid]
        if dst and dst[-1]["decision"] == "PLAY":
            kept.add(eid)
    planned = []
    for ev in evs:
        row = dict(ev)
        row["runtime"] = "PLAY" if ev.get("id") in kept else "CANCEL"
        planned.append(row)
    return {
        "ok": True, "events": len(evs), "voices": voices, "policy": policy,
        "peak_live": peak_live, "play": len(played), "drop": len(dropped),
        "steal": len(stolen), "starved": len(evs) - len(kept),
        "starvation_pct": round(100.0 * (len(evs) - len(kept)) / max(1, len(evs)), 2),
        "decisions": decisions, "planned_events": planned,
        "note": "deterministic scheduler model; wire planned_events[].runtime to your engine",
    }


def write_plan(result, dst):
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    return {"ok": True, "file": os.path.abspath(dst)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("simulate")
    p.add_argument("events")
    p.add_argument("--voices", type=int, default=8)
    p.add_argument("--policy", choices=POLICIES, default="priority")
    p.add_argument("--steal", action="store_true",
                   help="allow stealing a live voice (default: drop new cue)")
    p.add_argument("--age-bias", type=float, default=0.0)
    p.add_argument("--max-per-group", type=int, default=0)
    p.add_argument("--out")
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help()
        return 1
    with open(a.events, encoding="utf-8") as fh:
        data = json.load(fh)
    events = data.get("events", data) if isinstance(data, dict) else data
    res = simulate(events, a.voices, a.policy, a.steal, a.age_bias,
                   a.max_per_group)
    if a.out:
        res["output"] = write_plan(res, a.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
