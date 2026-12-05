#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bootstrap confidence intervals and sign flags for A/B comparisons.

ab_metrics reports point differences but no uncertainty, so a 0.3 dB LUFS gap
looks as meaningful as a 3 dB one. This bootstraps paired per-file differences
and reports the 95% interval plus a sign test, so a recommendation can be
marked SIGNIFICANT / INCONCLUSIVE instead of guessed.

  python scripts/ab_confidence.py compare --a before.json --b after.json --key lufs
  python scripts/ab_confidence.py compare --a before.json --b after.json --out ci.json

numpy + stdlib. Deterministic seed.
"""

import argparse
import json
import random
import sys

import numpy as np  # noqa: E402

DEFAULT_KEY = "lufs"


def _collect(doc, key):
    if isinstance(doc, list):
        rows = doc
    else:
        rows = doc.get("rows") or doc.get("files") or []
    out = {}
    for r in rows:
        if not isinstance(r, dict):
            continue
        ident = r.get("id") or r.get("file") or r.get("path")
        v = r.get(key)
        if ident is not None and isinstance(v, (int, float)):
            out[str(ident)] = float(v)
    return out


def compare(a_doc, b_doc, key=DEFAULT_KEY, seed=42, boots=2000, practical=1.0):
    a, b = _collect(a_doc, key), _collect(b_doc, key)
    ids = sorted(set(a) & set(b))
    if len(ids) < 2:
        return {"ok": False, "error": "need >=2 paired files", "paired": len(ids)}
    diffs = np.array([b[i] - a[i] for i in ids], float)
    rng = random.Random(seed)
    idx = [[rng.randrange(len(diffs)) for _ in range(len(diffs))]
           for _ in range(boots)]
    samples = np.array([diffs[i].mean() for i in idx])
    lo, hi = np.percentile(samples, [2.5, 97.5])
    mean = float(diffs.mean())
    pos = int((diffs > 0).sum())
    neg = int((diffs < 0).sum())
    # Two-sided sign test via normal approximation.
    n = pos + neg
    z = (abs(pos - neg) - 1) / np.sqrt(n) if n else 0.0
    significant = bool(z > 1.96)
    if significant and lo > practical:
        verdict = "SIGNIFICANT_INCREASE"
    elif significant and hi < -practical:
        verdict = "SIGNIFICANT_DECREASE"
    elif significant:
        verdict = "SIGNIFICANT_SMALL"
    else:
        verdict = "INCONCLUSIVE"
    return {
        "ok": True, "key": key, "paired": len(ids), "seed": seed,
        "mean_delta": round(mean, 4),
        "ci95": [round(float(lo), 4), round(float(hi), 4)],
        "signs": {"positive": pos, "negative": neg, "z": round(float(z), 3)},
        "practical_threshold": practical, "verdict": verdict,
        "hint": ("interval excludes zero and exceeds practical threshold"
                 if "SIGNIFICANT" in verdict and "SMALL" not in verdict
                 else "collect more paired samples before deciding"),
        "unpaired": sorted((set(a) ^ set(b)))[:10],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["compare"])
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--key", default=DEFAULT_KEY)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--practical", type=float, default=1.0)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    with open(args.a, encoding="utf-8") as f:
        a = json.load(f)
    with open(args.b, encoding="utf-8") as f:
        b = json.load(f)
    rep = compare(a, b, args.key, args.seed, practical=args.practical)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
