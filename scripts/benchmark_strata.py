#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stratified MRR for the retrieval benchmark.

benchmark.py reports one MRR over all cases, so a failure concentrated in one
intent category (e.g. Chinese colloquial) is hidden by good results elsewhere.
This groups cases by category and reports MRR/per-category plus coverage, so
the specific weak slice is visible.

  python scripts/benchmark_strata.py stratify --golden golden.json --out strata.json
  python scripts/benchmark_strata.py stratify --golden golden.json --min-cases 3

stdlib only. Consumes benchmark.py's golden/case format.
"""

import argparse
import json
import sys
from collections import defaultdict


def _cases(doc):
    if isinstance(doc, list):
        return doc
    for key in ("cases", "golden", "tests", "items"):
        if isinstance(doc.get(key), list):
            return doc[key]
    return []


def _category(case):
    for key in ("category", "intent", "family", "group", "type"):
        v = case.get(key)
        if v:
            return str(v)
    return "uncategorised"


def stratify(doc, min_cases=1):
    cases = _cases(doc)
    if not cases:
        return {"ok": False, "error": "no cases in golden set"}
    by = defaultdict(list)
    for c in cases:
        if not isinstance(c, dict):
            continue
        by[_category(c)].append(c)
    rows = []
    overall_rr = []
    for cat in sorted(by):
        group = by[cat]
        rrs = []
        for c in group:
            rank = c.get("rank") or c.get("hit_rank")
            if isinstance(rank, (int, float)) and rank > 0:
                rr = 1.0 / float(rank)
            elif c.get("hit") is True:
                rr = 1.0
            elif c.get("hit") is False:
                rr = 0.0
            else:
                continue
            rrs.append(rr)
        overall_rr.extend(rrs)
        mrr = sum(rrs) / len(rrs) if rrs else 0.0
        rows.append({"category": cat, "cases": len(group),
                     "scored": len(rrs), "mrr": round(mrr, 4),
                     "enough_data": len(group) >= min_cases})
    rows.sort(key=lambda r: r["mrr"])
    overall = sum(overall_rr) / len(overall_rr) if overall_rr else 0.0
    weak = [r for r in rows if r["mrr"] < overall - 0.1 and r["enough_data"]]
    return {"ok": True, "categories": len(rows), "cases": len(cases),
            "mrr_overall": round(overall, 4),
            "weak_categories": [r["category"] for r in weak],
            "rows": rows,
            "hint": ("focus on weak categories: " + ", ".join(r["category"] for r in weak)
                     if weak else "no category lags the overall MRR by >0.1")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["stratify"])
    ap.add_argument("--golden", required=True)
    ap.add_argument("--min-cases", type=int, default=1)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    with open(args.golden, encoding="utf-8") as f:
        doc = json.load(f)
    rep = stratify(doc, args.min_cases)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
