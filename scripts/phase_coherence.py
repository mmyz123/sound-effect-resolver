#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check whether a stereo cue collapses when folded to mono or narrow speakers.

Phase-polarity mistakes are invisible on headphones and catastrophic on a
phone speaker or in a game's mono surroudownmix. This measures L/R correlation,
mono fold-down level loss, out-of-phase energy and an M/S balance report, then
renders the mono fold for A/B checking.

  python scripts/phase_coherence.py stereo.wav --out mono_check.wav
  python scripts/phase_coherence.py stereo.wav --report-only

ffmpeg + numpy only.
"""

import argparse
import json
import math
import os
import subprocess
import wave

import numpy as np


def decode_stereo(ffmpeg, path, sr=48000):
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ac", "2",
                        "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 8:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    a = np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()
    return a.reshape(-1, 2)[:, 0], a.reshape(-1, 2)[:, 1]


def analyse(l, r, sr=48000):
    l, r = np.asarray(l, float), np.asarray(r, float)
    n = min(len(l), len(r))
    l, r = l[:n], r[:n]
    if n < 64:
        return {"ok": False, "error": "too short"}
    # Correlation over the whole signal and over 100 ms windows for local flips.
    den = np.sqrt(np.sum(l ** 2) * np.sum(r ** 2))
    corr = float(np.sum(l * r) / den) if den > 1e-12 else 0.0
    w = max(64, int(sr * 0.1))
    nw = n // w
    win_corr = []
    for i in range(nw):
        a, b = l[i * w:(i + 1) * w], r[i * w:(i + 1) * w]
        d = np.sqrt(np.sum(a ** 2) * np.sum(b ** 2))
        win_corr.append(float(np.sum(a * b) / d) if d > 1e-12 else 0.0)
    mono = 0.5 * (l + r)
    side = 0.5 * (l - r)
    rms_lr = np.sqrt(np.mean((l ** 2 + r ** 2) / 2.0))
    rms_mono = np.sqrt(np.mean(mono ** 2))
    fold_db = 20 * math.log10(max(rms_mono, 1e-12) / max(rms_lr, 1e-12)) \
        if rms_lr > 0 else -120.0
    side_ratio = np.sqrt(np.mean(side ** 2)) / max(np.sqrt(np.mean(mono ** 2)), 1e-12)
    flipped = sum(1 for c in win_corr if c < -0.3)
    verdict = "DANGER" if fold_db < -6.0 or flipped > max(1, nw // 5) else \
              "CAUTION" if fold_db < -3.0 else "SAFE"
    return {"ok": True, "samples": n, "correlation": round(corr, 4),
            "mono_fold_db": round(fold_db, 2),
            "side_to_mid_ratio": round(float(side_ratio), 3),
            "flipped_windows": flipped, "window_count": nw,
            "min_window_corr": round(min(win_corr), 3) if win_corr else 0.0,
            "verdict": verdict, "mono": mono,
            "advice": ("check L/R polarity or track phase" if verdict == "DANGER"
                       else "fold-down is acceptable" if verdict == "SAFE"
                       else "consider narrowing stereo width")}


def write_mono(path, mono, sr):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
    x = mono * (0.98 / peak) if peak > 0.98 else mono
    pcm = np.clip(x * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return os.path.abspath(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("--out")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--sr", type=int, default=48000)
    a = ap.parse_args(argv)
    l, r = decode_stereo(a.ffmpeg, a.src, a.sr)
    res = analyse(l, r, a.sr)
    mono = res.pop("mono", None)
    if a.out and mono is not None:
        res["output"] = write_mono(a.out, mono, a.sr)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
