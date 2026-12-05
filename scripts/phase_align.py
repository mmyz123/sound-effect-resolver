#!/usr/bin/env python3
"""Estimate and correct inter-track delay with GCC-PHAT cross-correlation."""
import argparse
import json
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402


def gcc_phat(ref, target, sr, max_lag_ms=500.0):
    x = np.asarray(ref, dtype=np.float64)
    y = np.asarray(target, dtype=np.float64)
    n = 1 << max(x.size + y.size - 1, 1024).bit_length()
    X = np.fft.rfft(x, n)
    Y = np.fft.rfft(y, n)
    cross = X * np.conj(Y)
    mag = np.abs(cross)
    phat = cross / np.maximum(mag, 1e-12)
    corr = np.fft.irfft(phat, n)
    limit = min(n // 2, int(sr * max_lag_ms / 1000.0))
    usable = np.concatenate((corr[-limit:], corr[:limit + 1]))
    idx = int(np.argmax(np.abs(usable))) - limit
    peak = float(np.abs(usable).max())
    mean = float(np.mean(np.abs(usable)))
    # Positive lag means the target arrives later than the reference.
    lag = -idx if idx > 0 else -idx
    return {"lag_samples": int(lag), "delay_ms": round(1000.0 * lag / sr, 3),
            "confidence": round(min(1.0, peak / max(mean * 8, 1e-12)), 4),
            "peak": round(peak, 6)}


def shift(sig, lag_samples):
    """Move a target earlier when lag is positive, keeping the original length."""
    x = np.asarray(sig, dtype=np.float64)
    out = np.zeros_like(x)
    if lag_samples > 0:
        src_start = min(lag_samples, len(x))
        out[:len(x) - src_start] = x[src_start:]
    elif lag_samples < 0:
        dst_start = min(-lag_samples, len(x))
        out[dst_start:] = x[:len(x) - dst_start]
    else:
        out[:] = x
    return out


def _write(path, sig, sr):
    pcm = np.clip(np.asarray(sig) * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def align(ffmpeg, reference, targets, max_lag_ms=500.0, out_dir=None):
    sig, sr = IA.decode(ffmpeg, reference, 48000)
    ref = np.asarray(sig, dtype=np.float64)
    results, aligned = [], []
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    for path in targets:
        t, tsr = IA.decode(ffmpeg, path, 48000)
        if tsr != sr:
            results.append({"file": path, "error": "SAMPLE_RATE_MISMATCH",
                            "reference_sr": sr, "file_sr": tsr})
            continue
        est = gcc_phat(ref, t, sr, max_lag_ms)
        row = {"file": os.path.abspath(path)}
        row.update(est)
        results.append(row)
        if out_dir and est["confidence"] >= 0.05:
            fixed = shift(t, est["lag_samples"])
            dst = os.path.join(out_dir, os.path.basename(path))
            _write(dst, fixed, sr)
            aligned.append({"file": dst, "lag_samples": est["lag_samples"]})
    good = [r for r in results if "error" not in r]
    return {"ok": True, "reference": os.path.abspath(reference), "sr": sr,
            "max_lag_ms": max_lag_ms, "count": len(results),
            "aligned_files": len(aligned), "results": results, "aligned": aligned,
            "mean_abs_delay_ms": round(float(np.mean([abs(r["delay_ms"]) for r in good])), 3)
            if good else 0.0}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("reference")
    ap.add_argument("targets", nargs="+")
    ap.add_argument("--out-dir")
    ap.add_argument("--max-lag-ms", type=float, default=500.0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    rep = align(a.ffmpeg, a.reference, a.targets, a.max_lag_ms, a.out_dir)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
