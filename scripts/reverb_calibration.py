#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Schroeder-integration T60 calibration for the shoebox reverb.

reverb_room.rir takes a requested RT60 but the generated exponential tail plus
early reflections does not always measure back to the same value. This renders
the IR, measures T20/T30 by Schroeder integration, reports the error and
suggests the RT60 input that will hit the target (closed loop, one iteration).

  python scripts/reverb_calibration.py calibrate --rt60 1.2 --dims 8,6,3
  python scripts/reverb_calibration.py calibrate --rt60 0.8 --dims 5,4,3 --out cal.json

numpy only; no ffmpeg required for the IR itself.
"""

import argparse
import json
import sys

import numpy as np  # noqa: E402

try:
    import reverb_room as RR  # noqa: E402
except ImportError:  # pragma: no cover
    RR = None


def measure_t60(ir, sr):
    """Measure T20/T30 via Schroeder backward integration (dB least squares)."""
    x = np.asarray(ir, float)
    x = x / (np.max(np.abs(x)) + 1e-12)
    energy = x ** 2
    schroeder = np.cumsum(energy[::-1])[::-1]
    total = schroeder[0]
    if total <= 0:
        return {"ok": False, "error": "silent IR"}
    db = 10.0 * np.log10(np.maximum(schroeder / total, 1e-12))

    def slope(lo, hi):
        idx = np.where((db <= lo) & (db >= hi))[0]
        if len(idx) < 8:
            return None
        t = idx / float(sr)
        m, b = np.polyfit(t, db[idx], 1)
        if m >= -1e-6:
            return None
        return -60.0 / m

    t20, t30 = slope(-5, -25), slope(-5, -35)
    est = t30 if t30 is not None else t20
    return {"ok": True, "t20_s": round(t20, 4) if t20 else None,
            "t30_s": round(t30, 4) if t30 else None,
            "t60_est_s": round(est, 4) if est is not None else None,
            "method": "schroeder T30" if t30 is not None else
                      ("schroeder T20" if t20 is not None else "insufficient decay")}


def calibrate(rt60, dims=(8.0, 6.0, 3.0), sr=48000, seed=0):
    if RR is None:
        return {"ok": False, "error": "reverb_room unavailable"}
    h, _ = RR.rir(dims, rt60, sr=sr, seed=seed)
    m = measure_t60(h, sr)
    if not m.get("ok") or m.get("t60_est_s") is None:
        m.update({"ok": False, "error": "cannot measure decay — shorten RT60"})
        return m
    measured = m["t60_est_s"]
    error = measured - rt60
    # First-order correction: rendered tail is approximately proportional to RT60.
    suggested = round(max(0.05, rt60 * rt60 / measured), 4)
    m.update({"requested_rt60_s": rt60, "dims": list(dims),
              "error_s": round(error, 4),
              "error_pct": round(100.0 * error / rt60, 2),
              "suggested_rt60_input": suggested,
              "verdict": "CALIBRATED" if abs(error) <= 0.1 * rt60 else "ADJUST",
              "note": "suggested input is a first-order estimate; re-measure after applying"})
    return m


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["calibrate", "measure"])
    ap.add_argument("--rt60", type=float, default=1.0)
    ap.add_argument("--dims", default="8,6,3")
    ap.add_argument("--ir")
    ap.add_argument("--sr", type=int, default=48000)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    if args.cmd == "calibrate":
        dims = tuple(float(x) for x in args.dims.split(","))
        rep = calibrate(args.rt60, dims, args.sr)
    else:
        if not args.ir:
            ap.error("--ir required for measure")
        import wave
        with wave.open(args.ir, "rb") as w:
            sr = w.getframerate()
            raw = w.readframes(w.getnframes())
        ir = np.frombuffer(raw, dtype="<i2").astype(float) / 32768.0
        rep = measure_t60(ir, sr)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
