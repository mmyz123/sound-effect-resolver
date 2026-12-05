#!/usr/bin/env python3
"""Analyse and normalise an external impulse response, optionally convolving a source."""
import argparse
import hashlib
import json
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402
import reverb_room as RV  # noqa: E402


def write24(path, x, sr):
    v = np.clip(np.asarray(x, dtype=np.float64), -1.0, 1.0)
    pcm = np.round(v * 8388607.0).astype("<i4")
    raw = bytearray()
    for n in pcm:
        raw += bytes((int(n) & 0xFF, (int(n) >> 8) & 0xFF, (int(n) >> 16) & 0xFF))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(sr)
        w.writeframes(bytes(raw))


def rt60(x, sr):
    e = np.asarray(x, dtype=np.float64) ** 2
    cum = np.cumsum(e[::-1])[::-1]
    if cum[0] <= 0:
        return None
    db = 10.0 * np.log10(np.maximum(cum / cum[0], 1e-12))
    times = np.arange(len(x)) / sr
    lo = np.where(db <= -5.0)[0]
    hi = np.where(db <= -35.0)[0]
    if not len(lo) or not len(hi) or hi[0] <= lo[0]:
        return None
    a, b = lo[0], hi[0]
    slope = (db[b] - db[a]) / max(1e-9, times[b] - times[a])
    return round(-60.0 / slope, 3) if slope < -1e-6 else None


def analyse(sig, sr):
    x = np.asarray(sig, dtype=np.float64)
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    thresh = peak * 0.001
    first = int(np.argmax(np.abs(x) > thresh)) if np.any(np.abs(x) > thresh) else 0
    tail = np.where(np.abs(x[first:]) > thresh)[0]
    last = int(tail[-1]) + first + 1 if len(tail) else len(x)
    head_ms = round(1000.0 * first / sr, 3)
    measured = rt60(x[first:last], sr)
    return {"samples": len(x), "sr": sr, "duration_ms": round(1000.0 * len(x) / sr, 2),
            "peak": round(peak, 6),
            "peak_dbfs": round(20 * np.log10(max(peak, 1e-9)), 2),
            "rms_dbfs": round(20 * np.log10(max(float(np.sqrt(np.mean(x ** 2))), 1e-9)), 2),
            "dc_offset": round(float(np.mean(x)), 8),
            "leading_silence_ms": head_ms,
            "usable_samples": last - first,
            "rt60_estimated_s": measured,
            "reverse_suspect": bool(first > len(x) * 0.5)}


def normalise(ffmpeg, src, dst, trim_silence=True, remove_dc=True,
              peak_dbfs=-1.0, max_seconds=8.0):
    sig, sr = IA.decode(ffmpeg, src, 48000)
    raw = analyse(sig, sr)
    x = np.asarray(sig, dtype=np.float64).copy()
    if remove_dc:
        x -= float(np.mean(x))
    if trim_silence and raw["usable_samples"] > 256:
        limit = min(len(x), int(max_seconds * sr))
        first = max(0, int(raw["leading_silence_ms"] * sr / 1000.0))
        x = x[first:limit]
    if len(x) < 256:
        return {"ok": False, "error": "IR_TOO_SHORT", "analysis": raw}
    peak = max(1e-9, float(np.max(np.abs(x))))
    target = 10.0 ** (peak_dbfs / 20.0)
    x = x / peak * target
    write24(dst, x, sr)
    rep = {"ok": True, "source": os.path.abspath(src),
           "output": os.path.abspath(dst), "analysis": raw,
           "normalised": analyse(x, sr), "peak_target_dbfs": peak_dbfs,
           "bit_depth": 24, "sha256": hashlib.sha256(open(dst, "rb").read()).hexdigest()}
    return rep


def convolve(ffmpeg, src, ir_path, dst, wet=0.3, dry=1.0):
    sig, sr = IA.decode(ffmpeg, src, 48000)
    imp, isr = IA.decode(ffmpeg, ir_path, 48000)
    if isr != sr:
        return {"ok": False, "error": "SAMPLE_RATE_MISMATCH", "sr": sr, "ir_sr": isr}
    y = RV.apply_reverb(np.asarray(sig, dtype=np.float64), sr,
                        np.asarray(imp, dtype=np.float64), dry=dry, wet=wet,
                        normalize=True)
    pcm = np.clip(y * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"ok": True, "file": os.path.abspath(dst), "ir": os.path.abspath(ir_path),
            "wet": wet, "dry": dry, "samples": len(y),
            "sha256": hashlib.sha256(open(dst, "rb").read()).hexdigest()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("normalise")
    n.add_argument("src")
    n.add_argument("dst")
    n.add_argument("--ffmpeg", default="ffmpeg")
    n.add_argument("--keep-silence", action="store_true")
    n.add_argument("--keep-dc", action="store_true")
    n.add_argument("--peak-dbfs", type=float, default=-1.0)
    n.add_argument("--max-seconds", type=float, default=8.0)
    c = sub.add_parser("convolve")
    c.add_argument("src")
    c.add_argument("ir")
    c.add_argument("dst")
    c.add_argument("--wet", type=float, default=0.3)
    c.add_argument("--dry", type=float, default=1.0)
    c.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "normalise":
        rep = normalise(a.ffmpeg, a.src, a.dst, not a.keep_silence,
                        not a.keep_dc, a.peak_dbfs, a.max_seconds)
    else:
        rep = convolve(a.ffmpeg, a.src, a.ir, a.dst, a.wet, a.dry)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
