#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Predict how a cue survives reduced sample rate / bit depth playback.

Mobile games and embedded devices silently resample and requantise audio. A
5 ms metallic tick can lose its whole identity at 22.05 kHz or 8-bit. This
simulates downsampling + requantisation offline, then scores how much of the
spectral centroid, bandwidth, peak and transient timing survives.

  python scripts/sample_accuracy.py click.wav --out report.json
  python scripts/sample_accuracy.py click.wav --rates 48000,22050,16000,8000

ffmpeg + numpy only.
"""

import argparse
import json
import os
import subprocess

import numpy as np


def decode(ffmpeg, path, sr=48000):
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 4:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()


def features(x, sr):
    x = np.asarray(x, float)
    if len(x) < 32:
        return {"error": "too short"}
    n = 1 << max(10, (len(x) - 1).bit_length())
    S = np.abs(np.fft.rfft(x * np.hanning(len(x)), n))
    f = np.fft.rfftfreq(n, 1.0 / sr)
    power = S ** 2 + 1e-12
    centroid = float(np.sum(f * power) / np.sum(power))
    idx = np.where(np.cumsum(power) >= 0.95 * np.sum(power))[0]
    rolloff = float(f[idx[0]]) if len(idx) else sr / 2
    env = np.abs(x)
    w = max(2, int(sr * 0.002))
    sm = np.convolve(env, np.ones(w) / w, mode="same")
    peak = int(np.argmax(sm))
    return {"centroid_hz": round(centroid, 1),
            "rolloff_95_hz": round(rolloff, 1),
            "peak_ms": round(peak * 1000.0 / sr, 2),
            "peak_abs": round(float(np.max(env)), 5),
            "rms": round(float(np.sqrt(np.mean(x ** 2))), 5)}


def simulate(x, sr, target_sr, bits):
    # Polyphase-ish: revert to target_sr by linear interpolation after decimation.
    if target_sr >= sr:
        return x.copy(), sr
    ratio = sr / float(target_sr)
    m = int(len(x) / ratio)
    idx = np.arange(m) * ratio
    i = np.floor(idx).astype(int)
    i = np.clip(i, 0, len(x) - 2)
    frac = idx - i
    y = (1.0 - frac) * x[i] + frac * x[i + 1]
    levels = 2 ** (bits - 1) - 1
    y = np.clip(np.round(y * levels) / levels, -1.0, 1.0)
    return y, target_sr


def score(original, reduced, sr, tsr):
    a, b = features(original, sr), features(reduced, tsr)
    if "error" in a or "error" in b:
        return {"ok": False, "error": "too short"}
    cent_err = abs(b["centroid_hz"] - a["centroid_hz"]) / max(a["centroid_hz"], 1.0)
    bw_err = abs(b["rolloff_95_hz"] - a["rolloff_95_hz"]) / max(a["rolloff_95_hz"], 1.0)
    timing_err = abs(b["peak_ms"] - a["peak_ms"])
    keep = max(0.0, 100.0 * (1.0 - 0.4 * cent_err - 0.3 * bw_err -
                             0.3 * min(1.0, timing_err / 5.0)))
    return {"ok": True, "rate": tsr, "original": a, "reduced": b,
            "centroid_error_pct": round(cent_err * 100, 2),
            "bandwidth_error_pct": round(bw_err * 100, 2),
            "timing_error_ms": round(timing_err, 2),
            "identity_kept_pct": round(keep, 1)}


def evaluate(ffmpeg, path, rates=(48000, 22050, 16000, 8000), bits=16, sr=48000):
    x = decode(ffmpeg, path, sr)
    rows = []
    for r in rates:
        y, tr = simulate(x, sr, int(r), bits)
        rows.append(score(x, y, sr, tr))
    worst = min(rows, key=lambda d: d.get("identity_kept_pct", 100))
    return {"ok": True, "source_sr": sr, "bits": bits, "rows": rows,
            "worst_rate": worst.get("rate"),
            "worst_identity_pct": worst.get("identity_kept_pct"),
            "advice": ("keep this cue at the highest rate" if
                       worst.get("identity_kept_pct", 100) < 70 else
                       "safe to downsample")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("--rates", default="48000,22050,16000,8000")
    ap.add_argument("--bits", type=int, default=16)
    ap.add_argument("--sr", type=int, default=48000)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    rates = [int(v) for v in a.rates.split(",") if v.strip()]
    res = evaluate(a.ffmpeg, a.src, rates, a.bits, a.sr)
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        res["report"] = os.path.abspath(a.out)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
