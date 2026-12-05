#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Configurable weights and per-axis deductions for the pack scorecard.

scorecard.py hardcodes WEIGHTS and prints one number. This accepts custom
weights (must sum to 1), recomputes the weighted score from the five axis
values and explains exactly how many points each axis cost, so a low score is
actionable instead of mysterious.

  python scripts/score_explain.py explain --axes integrity=95,loudness=70,variety=80,accessibility=60,efficiency=90
  python scripts/score_explain.py explain --axes integrity=95,loudness=70 --weights variety=0.3

stdlib only.
"""

import argparse
import json
import sys

DEFAULT_WEIGHTS = {"integrity": 0.25, "loudness": 0.20, "variety": 0.20,
                   "accessibility": 0.20, "efficiency": 0.15}
PRIORITY = {"integrity": "P0", "accessibility": "P0", "loudness": "P1",
            "variety": "P1", "efficiency": "P2"}


def _parse_kv(items):
    out = {}
    for item in items or []:
        for pair in str(item).split(","):
            if "=" not in pair:
                continue
            k, v = pair.split("=", 1)
            out[k.strip()] = float(v)
    return out


def explain(axes, weights=None):
    w = dict(DEFAULT_WEIGHTS)
    w.update(weights or {})
    s = sum(w.values())
    if abs(s - 1.0) > 1e-6:
        return {"ok": False, "error": "weights must sum to 1.0", "sum": round(s, 6)}
    unknown = set(w) - set(DEFAULT_WEIGHTS)
    if unknown:
        return {"ok": False, "error": "unknown axes", "unknown": sorted(unknown)}
    rows = []
    total = 0.0
    for name in sorted(DEFAULT_WEIGHTS):
        value = axes.get(name)
        if value is None:
            rows.append({"axis": name, "value": None, "weight": w[name],
                         "deduction": None, "priority": PRIORITY[name],
                         "scored": False})
            continue
        value = max(0.0, min(100.0, float(value)))
        contribution = w[name] * value
        deduction = round(w[name] * (100.0 - value), 4)
        total += contribution
        rows.append({"axis": name, "value": round(value, 2), "weight": w[name],
                     "contribution": round(contribution, 4),
                     "deduction": deduction, "priority": PRIORITY[name],
                     "scored": True})
    scored = [r for r in rows if r["scored"]]
    coverage = sum(w[r["axis"]] for r in scored)
    score = round(total / coverage, 2) if coverage > 0 else None
    ranked = sorted([r for r in scored if r["deduction"] > 0],
                    key=lambda r: -r["deduction"])
    return {"ok": True, "score": score, "weight_coverage": round(coverage, 4),
            "weights": w, "rows": rows,
            "biggest_deductions": [{"axis": r["axis"], "points": r["deduction"],
                                    "priority": r["priority"]} for r in ranked[:3]],
            "hint": ("fix " + ranked[0]["axis"] + " first (priority " +
                     PRIORITY[ranked[0]["axis"]] + ")") if ranked else
                    "all scored axes at 100"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["explain"])
    ap.add_argument("--axes", required=True)
    ap.add_argument("--weights", default="")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    rep = explain(_parse_kv([args.axes]), _parse_kv([args.weights]) if args.weights else {})
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
