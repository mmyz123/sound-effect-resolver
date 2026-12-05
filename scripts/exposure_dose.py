#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Estimate listening-exposure dose of a sound pack or play session.

Repeated UI ticks and long ambience beds can reach harmful levels over a
shift even when every single cue is quiet. Computes NIOSH-style dose from
LAeq-equivalent cue levels + repetition counts, and reports a plain-language
risk band and the max safe repetitions per hour. Advisory, not medical.

  python scripts/exposure_dose.py events.json --level-db 75 --hours 8 --out dose.json
  python scripts/exposure_dose.py events.json --pack --out dose.json

Event: {"id":"click","count_per_hour":1200,"duration_ms":30}
"""

import argparse
import json
import os

# NIOSH: 85 dBA for 8 h, 3 dB exchange rate (each +3 dB halves allowed time).
NIOSH_85_8H = 85.0
EXCHANGE_DB = 3.0
BANDS = ((100, "NEGLIGIBLE"), (200, "LOW"), (400, "MODERATE"),
         (800, "HIGH"), (1e18, "EXCESSIVE"))


def dose_for(level_db, seconds, reference=NIOSH_85_8H, exchange=EXCHANGE_DB):
    allowed_hours = 8.0 * 2 ** ((reference - level_db) / exchange)
    return seconds / 3600.0 / max(allowed_hours, 1e-9)


def band(d):
    for limit, name in BANDS:
        if d < limit:
            return name
    return "EXCESSIVE"


def analyse(events, level_db=75.0, hours=8.0, pack=False,
            reference=NIOSH_85_8H, exchange=EXCHANGE_DB):
    rows = []
    total_dose = 0.0
    for e in events:
        cnt = float(e.get("count_per_hour", 1))
        dur = float(e.get("duration_ms", 100)) / 1000.0
        lvl = float(e.get("level_db", level_db))
        hours_evt = hours if not pack else 1.0
        sec = cnt * dur * hours_evt
        d = dose_for(lvl, sec, reference, exchange)
        total_dose += d
        rows.append({"id": e.get("id", "?"), "level_db": lvl,
                     "repeats_per_hour": int(cnt),
                     "duration_ms": round(dur * 1000, 1),
                     "exposure_sec": round(sec, 2),
                     "dose_pct": round(d * 100, 3),
                     "max_repeats_per_hour": int(max(0, 3600.0 / max(dur, 1e-6) /
                         (8.0 * 2 ** ((reference - lvl) / exchange) * hours_evt)))})
    verdict = band(total_dose * 100)
    return {"ok": True, "events": len(rows), "hours": hours, "pack_mode": pack,
            "total_dose_pct": round(total_dose * 100, 3), "risk_band": verdict,
            "reference_db": reference, "exchange_db": exchange,
            "rows": rows,
            "advice": ("lower cue level or add rate limit" if total_dose > 1.0
                       else "exposure is within the advisory envelope"),
            "note": "NIOSH-style screening; not a medical assessment"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("events")
    ap.add_argument("--level-db", type=float, default=75.0)
    ap.add_argument("--hours", type=float, default=8.0)
    ap.add_argument("--pack", action="store_true",
                    help="treat counts as per-pack-bundle (1 hour baseline)")
    ap.add_argument("--reference", type=float, default=NIOSH_85_8H)
    ap.add_argument("--exchange", type=float, default=EXCHANGE_DB)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    with open(a.events, encoding="utf-8") as fh:
        data = json.load(fh)
    events = data.get("events", data) if isinstance(data, dict) else data
    res = analyse(events, a.level_db, a.hours, a.pack, a.reference, a.exchange)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["output"] = os.path.abspath(a.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
