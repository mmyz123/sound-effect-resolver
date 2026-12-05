"""Time-varying occlusion / obstruction filter with smooth transition curves.

Standard CLI: occlusion.py SRC --out OUT.wav --preset door|wall|head|curtain
              [--transition close|open|open_close|closed] [--ms 200]
              [--wet-room hall] [--wet 0.2] [--seed 0]
Output: JSON on stdout. 0=unobstructed, 1=fully occluded.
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

PRESETS = {
    "door": {"open_fc": 12000.0, "closed_fc": 900.0, "closed_db": -16.0},
    "wall": {"open_fc": 12000.0, "closed_fc": 450.0, "closed_db": -26.0},
    "head": {"open_fc": 12000.0, "closed_fc": 1800.0, "closed_db": -9.0},
    "curtain": {"open_fc": 10000.0, "closed_fc": 2500.0, "closed_db": -7.0},
}


def amount_curve(n, sr, transition="close", ms=200.0):
    """Smoothstep amount envelope in [0, 1]."""
    t = np.linspace(0.0, 1.0, n)
    w = max(1e-6, ms / 1000.0 * sr)
    if transition == "closed":
        return np.ones(n)
    if transition == "close":
        return np.clip(t * sr / w, 0, 1) ** 2 * (3 - 2 * np.clip(t * sr / w, 0, 1))
    if transition == "open":
        s = np.clip(1.0 - t * sr / w, 0, 1)
        return s * s * (3 - 2 * s)
    if transition == "open_close":
        half = max(1, n // 2)
        a = np.clip(np.arange(half) / w, 0, 1)
        up = a * a * (3 - 2 * a)
        b = np.clip(np.arange(n - half) / w, 0, 1)
        down = (1 - b) ** 2 * (1 + 2 * b)
        return np.concatenate([up, down])
    raise ValueError("unknown transition: %s" % transition)


def apply_filter(sig, sr, amount, preset="door"):
    """Overlap-add time-varying lowpass + gain. Returns (filtered, report)."""
    p = PRESETS.get(preset)
    if p is None:
        raise ValueError("unknown preset: %s (choose %s)" %
                         (preset, ",".join(sorted(PRESETS))))
    sig = np.asarray(sig, dtype=np.float64)
    n = len(sig)
    amount = np.asarray(amount, dtype=np.float64)
    if len(amount) != n:
        amount = np.interp(np.linspace(0, 1, n),
                           np.linspace(0, 1, max(2, len(amount))), amount)
    size = 1024
    hop = size // 2
    win = np.hanning(size)
    out = np.zeros(n)
    norm = np.zeros(n)
    fc_min, fc_max = p["closed_fc"], p["open_fc"]
    amp = []
    for start in range(0, n + hop, hop):
        lo = start - hop // 2
        hi = lo + size
        a = float(np.clip(amount[min(max(start, 0), n - 1)], 0, 1))
        fc = fc_max * (fc_min / fc_max) ** a
        db = p["closed_db"] * a
        gain = 10 ** (db / 20.0)
        src_lo = max(0, lo)
        src_hi = min(n, hi)
        if src_lo >= src_hi:
            break
        block = np.zeros(size)
        block[src_lo - lo:src_hi - lo] = sig[src_lo:src_hi]
        spec = np.fft.rfft(block * win)
        freq = np.fft.rfftfreq(size, 1.0 / sr)
        mag = 1.0 / np.sqrt(1.0 + (freq / max(fc, 40.0)) ** 4)
        spec *= mag * gain
        res = np.fft.irfft(spec, size) * win
        dst_lo = max(0, lo)
        dst_hi = min(n, hi)
        out[dst_lo:dst_hi] += res[dst_lo - lo:dst_hi - lo]
        norm[dst_lo:dst_hi] += win[dst_lo - lo:dst_hi - lo] ** 2
        amp.append(a)
    valid = norm > 1e-8
    out[valid] /= norm[valid]
    return out, {"lowpass_hz_range": [round(fc_max, 1), round(fc_min, 1)],
                 "attenuation_db_range": [0.0, round(p["closed_db"], 2)],
                 "amount_mean": round(float(np.mean(amp)), 4) if amp else 0.0,
                 "frames": len(amp)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--preset", default="door", choices=sorted(PRESETS))
    ap.add_argument("--transition", default="close",
                    choices=("close", "open", "open_close", "closed"))
    ap.add_argument("--ms", type=float, default=200.0)
    ap.add_argument("--wet-room", default=None)
    ap.add_argument("--wet", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    sig = RV.decode(a.ffmpeg, a.src, 48000)
    sr = 48000
    amt = amount_curve(len(sig), sr, a.transition, a.ms)
    filt, rep = apply_filter(sig, sr, amt, a.preset)
    if a.wet_room:
        dims, rt60 = RV._resolve_preset(a.wet_room)
        h, hrep = RV.rir(dims, rt60, sr=sr, seed=a.seed)
        tail = RV.convolve(filt, h)
        pad = np.pad(filt, (0, max(0, len(tail) - len(filt))))
        filt = pad + float(a.wet) * tail
        rep["wet_room"] = a.wet_room
        rep["wet_rt60"] = hrep.get("rt60_target_s")
    info = RV.write_wav(a.out, filt, sr)
    rep.update({"ok": True, "input_samples": len(sig), "output": info,
                "transition": a.transition, "transition_ms": a.ms,
                "preset": a.preset,
                "curve_sha256": hashlib.sha256(amt.tobytes()).hexdigest()[:16]})
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
