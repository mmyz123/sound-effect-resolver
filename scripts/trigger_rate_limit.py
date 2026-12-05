#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Find UI/game cues that can be triggered faster than they can be heard.

A hover click firing 30 times a second becomes a buzz; a coin cue spammed by
an auto-clicker becomes noise. Given min-gap rules per cue (or defaults by
family), scan an event log for violations and propose a rate limit + cooldown
policy. Works on event timelines, no audio needed.

  python scripts/trigger_rate_limit.py events.json --out limits.json
  python scripts/trigger_rate_limit.py events.json --default-gap 120

Event: {"id":"ui_hover","t_ms":0,"family":"ui"}  (t_ms may repeat/list)
"""

import argparse
import json
import os
from collections import defaultdict

DEFAULT_GAPS = {"ui": 120, "click": 90, "footstep": 260, "impact": 140,
                "coin": 180, "alert": 600, "ambient": 1000}


def analyse(events, default_gap=120, custom=None):
    custom = custom or {}
    by_id = defaultdict(list)
    for e in events:
        by_id[e.get("id", "?")].append(float(e.get("t_ms", 0)))
    rows = []
    for cue, times in sorted(by_id.items()):
        ts = sorted(times)
        fam = next((e.get("family", "") for e in events if e.get("id") == cue), "")
        gap = float(custom.get(cue, custom.get(fam, DEFAULT_GAPS.get(fam, default_gap))))
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        violations = [(i, round(g, 1)) for i, g in enumerate(gaps) if g < gap]
        rate = len(ts) / max((ts[-1] - ts[0]) / 1000.0, 0.001) if len(ts) > 1 else 0.0
        rows.append({"cue": cue, "family": fam, "count": len(ts),
                     "min_gap_ms": round(min(gaps), 1) if gaps else None,
                     "required_gap_ms": gap, "violations": len(violations),
                     "events_per_sec": round(rate, 2),
                     "cooldown_ms": int(gap),
                     "verdict": "RATE_LIMIT" if violations else "OK",
                     "examples": violations[:5]})
    bad = [r for r in rows if r["verdict"] != "OK"]
    return {"ok": True, "cues": len(rows), "violations": len(bad),
            "rows": rows, "default_gap_ms": default_gap,
            "verdict": "PASS" if not bad else "LIMIT_REQUIRED",
            "note": "counts gaps < required; cooldown_ms is the proposed limit"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("events")
    ap.add_argument("--default-gap", type=float, default=120)
    ap.add_argument("--custom", help="JSON file {cue: gap_ms}")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    with open(a.events, encoding="utf-8") as fh:
        data = json.load(fh)
    events = data.get("events", data) if isinstance(data, dict) else data
    custom = {}
    if a.custom:
        with open(a.custom, encoding="utf-8") as fh:
            custom = json.load(fh)
    res = analyse(events, a.default_gap, custom)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["output"] = os.path.abspath(a.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
