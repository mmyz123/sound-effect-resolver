#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Spend a pack's Bark-band "attention budget" across a mix.

Two sounds 3 Bark apart cannot both be heard when one is 12 dB louder. Given
cues with centre frequency and level, compute pairwise masking at the critical
band resolution, sum the masked energy per band and report which cues will be
swallowed. More principled than a flat "avoid 1–4 kHz" rule.

  python scripts/bark_mask_budget.py cues.json --out budget.json
  python scripts/bark_mask_budget.py cues.json --threshold 8

Cue: {"id":"coin","f_hz":2600,"level_dbfs":-14,"t_ms":0,"duration_ms":120}
"""

import argparse
import json
import math
import os

CRITICAL_BANDS = [20, 100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270, 1480,
                  1720, 2000, 2320, 2700, 3150, 3700, 4400, 5300, 6400, 7700,
                  9500, 12000, 15500]


def bark(f):
    f = max(20.0, min(20000.0, float(f)))
    return 13.0 * math.atan(0.00076 * f) + 3.5 * math.atan((f / 7500.0) ** 2)


def band_index(f):
    return max(0, min(len(CRITICAL_BANDS) - 1,
                      next((i for i, b in enumerate(CRITICAL_BANDS) if f <= b),
                           len(CRITICAL_BANDS) - 1)))


def mask_amount(masker_level, masker_f, target_f):
    dz = abs(bark(masker_f) - bark(target_f))
    if dz > 8.0:
        return 0.0
    # Spreading function: strongest within 1–2 Bark, tapering to 8 Bark.
    spread = max(0.0, 1.0 - dz / 8.0) ** 1.6
    return max(0.0, masker_level + 12.0 * spread - 12.0)


def budget(cues, threshold=8.0):
    rows = []
    for c in cues:
        f = float(c.get("f_hz", 1000))
        lvl = float(c.get("level_dbfs", -18))
        t = float(c.get("t_ms", 0))
        dur = float(c.get("duration_ms", 200))
        rows.append({"id": c.get("id", "?"), "f_hz": f, "bark": round(bark(f), 2),
                     "band": band_index(f), "level_dbfs": lvl,
                     "start_ms": t, "end_ms": t + dur})
    masked = []
    for i, a in enumerate(rows):
        for j, b in enumerate(rows):
            if i == j:
                continue
            overlap = min(a["end_ms"], b["end_ms"]) - max(a["start_ms"], b["start_ms"])
            if overlap <= 0:
                continue
            m = mask_amount(a["level_dbfs"], a["f_hz"], b["f_hz"])
            if m > b["level_dbfs"] + threshold:
                masked.append({"masked": b["id"], "by": a["id"],
                               "mask_db": round(m - b["level_dbfs"], 2),
                               "overlap_ms": round(overlap, 1)})
    per_band = {}
    for r in rows:
        per_band.setdefault(r["band"], []).append(r["id"])
    crowded = {b: v for b, v in per_band.items() if len(v) >= 3}
    return {"ok": True, "cues": len(rows), "masked_pairs": masked,
            "masked_cues": sorted({m["masked"] for m in masked}),
            "crowded_bands": crowded, "threshold_db": threshold,
            "verdict": "CLEAR" if not masked else "MASKING",
            "note": "simplified spreading function; verify by listening"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cues")
    ap.add_argument("--threshold", type=float, default=8.0)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    with open(a.cues, encoding="utf-8") as fh:
        data = json.load(fh)
    cues = data.get("cues", data) if isinstance(data, dict) else data
    res = budget(cues, a.threshold)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["output"] = os.path.abspath(a.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
