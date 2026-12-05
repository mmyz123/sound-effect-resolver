"""Crossfade between two room impulse responses (e.g. exterior -> hall).

Standard CLI: reverb_zone.py SRC --out OUT.wav --from outdoor --to hall
              [--cross-ms 500] [--wet 0.3] [--seed 0]
Output: JSON on stdout. Deterministic for fixed inputs/seed.
"""
import argparse
import hashlib
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import reverb_room as RV  # noqa: E402


def build_ir(name, sr, seed=0):
    dims, rt60 = RV._resolve_preset(name)
    h, rep = RV.rir(dims, rt60, sr=sr, seed=seed)
    return h, {"room": name, "rt60": rep.get("rt60_target_s", rt60),
               "samples": len(h)}


def crossfade(src, sr, ir_a, ir_b, cross_ms=500.0, wet=0.3, dry=1.0):
    """Return (audio, report) with a constant-power transition between IRs."""
    src = np.asarray(src, dtype=np.float64)
    ta = RV.convolve(src, ir_a)
    tb = RV.convolve(src, ir_b)
    n = max(len(src), len(ta), len(tb))
    ta = np.pad(ta, (0, n - len(ta)))
    tb = np.pad(tb, (0, n - len(tb)))
    cross = max(1, min(n, int(sr * cross_ms / 1000.0)))
    a = np.ones(n)
    b = np.zeros(n)
    idx = np.arange(cross, dtype=np.float64) / cross
    a[:cross] = np.cos(idx * np.pi / 2.0)
    b[:cross] = np.sin(idx * np.pi / 2.0)
    a[cross:] = 0.0
    b[cross:] = 1.0
    tail = a * ta + b * tb
    padded = np.pad(src, (0, n - len(src)))
    out = dry * padded + float(wet) * tail
    peak = float(np.max(np.abs(out))) if n else 0.0
    src_peak = float(np.max(np.abs(src))) if len(src) else 0.0
    if peak > 1e-9 and src_peak > 1e-9:
        out = out * (min(0.98, src_peak) / peak)
    report = {
        "samples": n,
        "cross_samples": cross,
        "cross_ms": round(1000.0 * cross / sr, 2),
        "wet": float(wet), "dry": float(dry),
        "transition": "constant_power",
    }
    return out, report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--from", dest="room_a", default="studio")
    ap.add_argument("--to", dest="room_b", default="hall")
    ap.add_argument("--cross-ms", type=float, default=500.0)
    ap.add_argument("--wet", type=float, default=0.3)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    src = RV.decode(a.ffmpeg, a.src, 48000)
    sr = 48000
    ha, meta_a = build_ir(a.room_a, sr, a.seed)
    hb, meta_b = build_ir(a.room_b, sr, a.seed)
    out, rep = crossfade(src, sr, ha, hb, a.cross_ms, a.wet)
    info = RV.write_wav(a.out, out, sr)
    rep.update({"ok": True, "room_a": meta_a, "room_b": meta_b,
                "output": info,
                "spec_sha256": hashlib.sha256(json.dumps(
                    [a.room_a, a.room_b, a.cross_ms, a.wet, a.seed],
                    sort_keys=True).encode()).hexdigest()[:16]})
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
