#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Approximate bandwidth extension for narrowband/source-limited effects.

Two modes:
  harmonic  - soft nonlinearity adds odd harmonics above the original band
  spectral  - upsample and mirror the spectrum into the new top octave with
              deterministic randomized phase (a texture, not a restoration)

Useful for making 8-bit or telephone-filtered material sit alongside modern
wideband assets. Always audition: this invents high-frequency energy, it does
not recover what was lost. Output sample rate is doubled in spectral mode.

  python scripts/bandwidth_extend.py narrow.wav --out wide.wav --mode spectral
  python scripts/bandwidth_extend.py narrow.wav --out warm.wav --mode harmonic --amount 0.3
"""

import argparse
import json
import math
import os
import subprocess
import sys
import wave

import numpy as np


def decode(ffmpeg, path, sr):
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 4:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()


def write_wav(path, x, sr):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak > 0.98:
        x = x * (0.98 / peak)
    pcm = np.clip(x * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return os.path.abspath(path)


def harmonic_extend(x, amount=0.3, drive=3.0):
    y = x + float(amount) * np.tanh(float(drive) * x) / float(drive)
    return y, x.size * 2


def spectral_extend(x, sr, amount=0.4, seed=0):
    n = len(x)
    up = np.zeros(2 * n)
    up[::2] = x
    spec = np.fft.rfft(up)
    freq = np.fft.rfftfreq(len(up), 1.0 / sr)
    nyq_orig = sr / 2.0
    old_band = freq <= nyq_orig
    new_band = freq > nyq_orig
    # remove zero-stuff images in the top octave
    spec[new_band] = 0.0
    old_idx = np.flatnonzero(old_band)
    new_idx = np.flatnonzero(new_band)
    k = min(len(old_idx) - 2, len(new_idx))
    if k > 1:
        rng = np.random.default_rng(seed)
        src = spec[old_idx[1:k + 1]]
        phase = np.exp(1j * rng.uniform(0, 2 * math.pi, k))
        spec[new_idx[:k]] += float(amount) * np.conj(src[::-1]) * phase
    out = np.fft.irfft(spec, len(up))[:n * 2]
    return out, sr * 2


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["harmonic", "spectral"], default="spectral")
    ap.add_argument("--amount", type=float, default=0.4)
    ap.add_argument("--drive", type=float, default=3.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--sr", type=int, default=22050)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    x = decode(a.ffmpeg, a.src, a.sr)
    if a.mode == "harmonic":
        y, _ = harmonic_extend(x, a.amount, a.drive)
        out_sr = a.sr
    else:
        y, out_sr = spectral_extend(x, a.sr, a.amount, a.seed)
    rep = {"mode": a.mode, "amount": a.amount, "seed": a.seed,
           "input_sr": a.sr, "output_sr": out_sr,
           "input_samples": len(x), "output_samples": len(y),
           "note": "invented high-frequency texture; audition before delivery",
           "output": write_wav(a.out, y, out_sr)}
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
