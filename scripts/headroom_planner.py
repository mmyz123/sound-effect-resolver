#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Plan bus headroom for a simultaneous-cue mix before it clips.

Given a list of cues (LUFS + peak + probability of co-trigger), estimate the
statistical and worst-case summed level per bus, recommend trim/gain values,
and flag buses that will clip. This is the missing bridge between per-file
normalisation and a mix that survives 20 events firing at once.

  python scripts/headroom_planner.py plan cues.json --ceiling -1.5 --out plan.json

cues.json: {"cues": [{"id":"hit","bus":"sfx","lufs":-14,"tp":-1.2,
                       "co_trigger":0.3}, ...]}
"""

import argparse
import json
import math
import os


def plan(cues, ceiling=-1.5, headroom=1.5, max_gain=6.0):
    buses = {}
    for c in cues:
        bus = c.get("bus", "master")
        buses.setdefault(bus, []).append(c)
    rows = []
    for bus, items in sorted(buses.items()):
        # RMS sum (independent sources) and coherent worst case (all aligned).
        power = sum(10 ** (float(i.get("lufs", -18.0)) / 10.0) *
                    float(i.get("co_trigger", 0.5)) for i in items)
        rms_lufs = 10 * math.log10(power) if power > 0 else -120.0
        coherent = sum(10 ** (float(i.get("tp", -3.0)) / 20.0) for i in items)
        worst_tp = 20 * math.log10(coherent) if coherent > 0 else -120.0
        trim = min(max_gain, ceiling - headroom - worst_tp)
        rows.append({"bus": bus, "cues": len(items),
                     "rms_sum_lufs": round(rms_lufs, 2),
                     "worst_tp_dbfs": round(worst_tp, 2),
                     "recommended_trim_db": round(trim, 2),
                     "clips_without_trim": worst_tp > ceiling,
                     "trim_sufficient": worst_tp + trim <= ceiling + 0.01})
    bad = [r for r in rows if r["clips_without_trim"]]
    return {"ok": True, "ceiling_dbfs": ceiling, "headroom_db": headroom,
            "buses": rows, "at_risk": len(bad),
            "verdict": "PASS" if not bad else "TRIM_REQUIRED",
            "note": "RMS sum assumes independent cues; worst case assumes phase alignment"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cues")
    ap.add_argument("--ceiling", type=float, default=-1.5)
    ap.add_argument("--headroom", type=float, default=1.5)
    ap.add_argument("--max-gain", type=float, default=6.0)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    with open(a.cues, encoding="utf-8") as fh:
        data = json.load(fh)
    cues = data.get("cues", data) if isinstance(data, dict) else data
    res = plan(cues, a.ceiling, a.headroom, a.max_gain)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["output"] = os.path.abspath(a.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
