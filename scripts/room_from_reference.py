#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Estimate a room from a reference recording, then render a matching cue.

Instead of guessing "small / hall", measure the reference's late decay (T20/T30
via Schroeder integration) and high/low energy balance, pick the closest
preset from reverb_room.py, and convolve a target cue with a generated IR at a
wet level that matches the reference's direct/reverb ratio.

  python scripts/room_from_reference.py reference.wav cue.wav --out matched.wav
  python scripts/room_from_reference.py reference.wav --measure-only

ffmpeg + numpy only; IR synthesis reuses reverb_room.rir().
"""

import argparse
import json
import math
import os
import subprocess

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
import sys
sys.path.insert(0, HERE)

import reverb_room as RR  # noqa: E402

PRESETS = {
    "bathroom": {"dims": (2.2, 1.8, 2.5), "rt60": 0.55},
    "small": {"dims": (3.4, 2.8, 2.6), "rt60": 0.38},
    "studio": {"dims": (5.5, 4.2, 3.0), "rt60": 0.30},
    "hall": {"dims": (18.0, 14.0, 8.0), "rt60": 1.80},
    "cathedral": {"dims": (30.0, 22.0, 18.0), "rt60": 3.60},
}


def decode(ffmpeg, path, sr):
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 4:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()


def measure(x, sr):
    x = np.asarray(x, float)
    if len(x) < sr // 10:
        return {"ok": False, "error": "too short to estimate a room"}
    # Energy decay curve (Schroeder integration) on a log-spaced frame grid.
    hop = max(64, int(sr * 0.01))
    n = len(x) // hop
    frame = x[:n * hop].reshape(n, hop)
    e = np.sum(frame ** 2, axis=1)
    ec = np.cumsum(e[::-1])[::-1]
    if ec[0] <= 0:
        return {"ok": False, "error": "silent reference"}
    db = 10 * np.log10(np.maximum(ec / ec[0], 1e-12))
    times = np.arange(n) * hop / sr
    def t_at(level):
        idx = np.where(db <= level)[0]
        return float(times[idx[0]]) if len(idx) else None
    t20a, t20b = t_at(-5.0), t_at(-25.0)
    t30a, t30b = t_at(-5.0), t_at(-35.0)
    t20 = 3.0 * (t20b - t20a) if t20a is not None and t20b is not None else None
    t30 = 2.0 * (t30b - t30a) if t30a is not None and t30b is not None else None
    rt = t30 or t20
    if rt is None or not math.isfinite(rt):
        rt = 0.3
    rt = max(0.08, min(6.0, rt))
    # Brightness: late energy above 2 kHz vs below, via FFT of the tail.
    tail = x[int(len(x) * 0.3):]
    if len(tail) > 256:
        w = np.hanning(len(tail))
        S = np.abs(np.fft.rfft(tail * w))
        f = np.fft.rfftfreq(len(tail), 1.0 / sr)
        hi = float(np.sum(S[f >= 2000])) + 1e-12
        lo = float(np.sum(S[f < 2000])) + 1e-12
        bright = 20 * math.log10(hi / lo)
    else:
        bright = 0.0
    # Direct/reverb proxy: first 30 ms energy vs the following 300 ms.
    head = int(sr * 0.03)
    early = float(np.sum(x[:head] ** 2))
    later = float(np.sum(x[head:head + int(sr * 0.3)] ** 2))
    dry_ratio = early / (early + later + 1e-12)
    return {"ok": True, "rt60_est_s": round(rt, 3),
            "t20_s": round(t20, 3) if t20 else None,
            "t30_s": round(t30, 3) if t30 else None,
            "brightness_db": round(bright, 2),
            "direct_ratio": round(dry_ratio, 3),
            "note": "T20/T30 from Schroeder decay; brightness of tail"}


def closest_preset(rt, brightness_db):
    best, score = None, 1e18
    for name, cfg in PRESETS.items():
        r = math.log(max(cfg["rt60"], 0.01) / max(rt, 0.01))
        pen = abs(r) + 0.006 * abs(brightness_db)
        if pen < score:
            best, score = name, pen
    return best


def match(ffmpeg, reference, cue, out, sr=48000, wet=None, seed=0):
    ref = decode(ffmpeg, reference, sr)
    target = decode(ffmpeg, cue, sr)
    m = measure(ref, sr)
    if not m.get("ok"):
        return m
    preset = closest_preset(m["rt60_est_s"], m["brightness_db"])
    cfg = PRESETS[preset]
    h, rep = RR.rir(cfg["dims"], cfg["rt60"], sr=sr, seed=seed)
    w = float(wet) if wet is not None else round(1.0 - m["direct_ratio"], 3)
    mixed = RR.apply_reverb(target, sr, h, dry=1.0, wet=w, normalize=True)
    # Write with the reverb module (24-bit WAV).
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    import wave
    pcm = np.clip(mixed * 8388607.0, -8388608, 8388607).astype("<i4")
    raw = b"".join(int(v).to_bytes(3, "little", signed=True) for v in pcm)
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(3)
        f.setframerate(sr)
        f.writeframes(raw)
    m.update({"ok": True, "preset": preset, "dims": cfg["dims"],
              "ir_rt60_s": cfg["rt60"], "wet": w,
              "output": os.path.abspath(out),
              "ir_report": rep})
    return m


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("reference")
    ap.add_argument("cue", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--measure-only", action="store_true")
    ap.add_argument("--wet", type=float)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--sr", type=int, default=48000)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)
    if a.measure_only:
        m = measure(decode(a.ffmpeg, a.reference, a.sr), a.sr)
        if m.get("ok"):
            m["preset"] = closest_preset(m["rt60_est_s"], m["brightness_db"])
    else:
        if not a.cue or not a.out:
            ap.error("matching needs CUE and --out (or use --measure-only)")
        m = match(a.ffmpeg, a.reference, a.cue, a.out, a.sr, a.wet, a.seed)
    print(json.dumps(m, ensure_ascii=False, indent=2))
    return 0 if m.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
