#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure how much a lossy codec blunts the attack of a transient cue.

Peak level and LUFS can stay identical while the first 5–20 ms loses its
punch — the classic "sounds dull" complaint after OGG/MP3 encode. This compares
original vs encoded rise time, peak-shift and early-energy ratio using ffmpeg
decode, and gives a pass/fail at a configurable tolerance.

  python scripts/transient_fidelity.py original.wav encoded.ogg --out report.json
  python scripts/transient_fidelity.py original.wav encoded.ogg --window-ms 20 --tol 0.25

ffmpeg + numpy only.
"""

import argparse
import json
import os
import subprocess

import numpy as np


def decode(ffmpeg, path, sr):
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 4:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()


def onset_metrics(x, sr, window_ms=20.0):
    x = np.asarray(x, float)
    if len(x) < 64:
        return {"error": "too short"}
    env = np.abs(x)
    w = max(8, int(sr * window_ms / 1000.0))
    # Sliding peak envelope, then locate the steepest rise.
    kernel = np.ones(w) / w
    smooth = np.convolve(env, kernel, mode="same")
    peak = int(np.argmax(smooth))
    start = max(0, peak - w * 3)
    seg = smooth[start:peak + 1]
    if len(seg) < 2:
        return {"error": "no onset"}
    diff = np.diff(seg)
    j = int(np.argmax(diff))
    rise_ms = (j + 1) * 1000.0 / sr
    total = float(np.sum(env ** 2)) + 1e-12
    early = float(np.sum(env[:min(len(env), w * 2)] ** 2)) / total
    return {"peak_ms": round(peak * 1000.0 / sr, 3),
            "rise_ms": round(rise_ms, 3),
            "early_energy_ratio": round(early, 4),
            "peak_abs": round(float(np.max(env)), 5)}


def compare(ffmpeg, original, encoded, sr=48000, window_ms=20.0, tol=0.25):
    a = decode(ffmpeg, original, sr)
    b = decode(ffmpeg, encoded, sr)
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    ma = onset_metrics(a, sr, window_ms)
    mb = onset_metrics(b, sr, window_ms)
    if "error" in ma or "error" in mb:
        return {"ok": False, "error": ma.get("error") or mb.get("error")}
    rise_ratio = mb["rise_ms"] / max(ma["rise_ms"], 0.001)
    early_loss = (ma["early_energy_ratio"] - mb["early_energy_ratio"])
    peak_shift = mb["peak_abs"] / max(ma["peak_abs"], 1e-9)
    degraded = (rise_ratio > 1.0 + tol or early_loss > tol or
                abs(peak_shift - 1.0) > tol)
    return {"ok": True, "original": ma, "encoded": mb,
            "rise_ratio": round(rise_ratio, 3),
            "early_energy_loss": round(early_loss, 4),
            "peak_ratio": round(peak_shift, 3),
            "tolerance": tol, "verdict": "DEGRADED" if degraded else "PRESERVED",
            "advice": (["use WAV for this cue" if degraded else
                        "codec preserves the attack"],)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("original")
    ap.add_argument("encoded")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--sr", type=int, default=48000)
    ap.add_argument("--window-ms", type=float, default=20.0)
    ap.add_argument("--tol", type=float, default=0.25)
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    res = compare(a.ffmpeg, a.original, a.encoded, a.sr, a.window_ms, a.tol)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["report"] = os.path.abspath(a.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
