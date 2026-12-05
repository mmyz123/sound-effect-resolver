#!/usr/bin/env python3
"""Deterministic compressor, gate, expander and limiter with a gain-reduction log."""
import argparse
import csv
import json
import math
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

MODES = ("compressor", "gate", "expander", "limiter")


def process(sig, sr, mode="compressor", threshold_db=-18.0, ratio=4.0,
            knee_db=6.0, attack_ms=5.0, release_ms=120.0, makeup_db=0.0,
            log_csv=None):
    if mode not in MODES:
        raise ValueError("mode must be one of " + ",".join(MODES))
    x = np.asarray(sig, dtype=np.float64)
    if not len(x):
        raise ValueError("empty input")
    if mode == "limiter":
        threshold_db, ratio, attack_ms, release_ms = -1.5, 20.0, 0.5, 40.0
    a = math.exp(-math.log(9.0) / max(1.0, sr * attack_ms / 1000.0))
    r = math.exp(-math.log(9.0) / max(1.0, sr * release_ms / 1000.0))
    env, env_db, gain_db = 0.0, [], []
    half = max(0.0, knee_db) / 2.0
    for i, v in enumerate(x):
        mag = abs(v)
        coef = a if mag > env else r
        env = coef * env + (1.0 - coef) * mag
        level = 20.0 * math.log10(env + 1e-9)
        if mode == "compressor" or mode == "limiter":
            if half > 0 and abs(level - threshold_db) < half:
                d = level - threshold_db + half
                target = threshold_db + d + (1.0 / ratio - 1.0) * d * d / (2.0 * half)
            else:
                target = threshold_db + (level - threshold_db) / ratio if level > threshold_db else level
        elif mode == "expander":
            target = threshold_db + (level - threshold_db) * ratio if level < threshold_db else level
        else:  # gate
            target = level if level >= threshold_db else -90.0
        gr = min(0.0, target - level)
        gain_db.append(gr)
        env_db.append(level)
    gains = np.asarray(gain_db)
    lin = 10.0 ** (gains / 20.0) * 10.0 ** (makeup_db / 20.0)
    y = x * lin
    peak = max(1e-9, float(np.max(np.abs(y))))
    y = y / peak * 0.98 if peak > 0.98 else y
    active = gains < -0.1
    rep = {"ok": True, "mode": mode, "samples": len(x), "sr": sr,
           "threshold_db": threshold_db, "ratio": ratio,
           "attack_ms": attack_ms, "release_ms": release_ms,
           "makeup_db": makeup_db,
           "max_gr_db": round(float(np.min(gains)), 2),
           "mean_gr_db": round(float(np.mean(gains)), 3),
           "active_ratio": round(float(np.mean(active)), 4),
           "peak_out_db": round(20 * math.log10(max(1e-9, float(np.max(np.abs(y))))), 2),
           "rms_in_db": round(20 * math.log10(max(1e-9, float(np.sqrt(np.mean(x ** 2))))), 2),
           "rms_out_db": round(20 * math.log10(max(1e-9, float(np.sqrt(np.mean(y ** 2))))), 2)}
    if log_csv:
        step = max(1, len(x) // 2000)
        with open(log_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["sample", "level_db", "gr_db"])
            for i in range(0, len(x), step):
                w.writerow([i, round(env_db[i], 2), round(gains[i], 2)])
        rep["log_csv"] = os.path.abspath(log_csv)
    return y, rep


def render(ffmpeg, src, dst, **kw):
    sig, sr = IA.decode(ffmpeg, src, 48000)
    y, rep = process(sig, sr, **kw)
    pcm = np.clip(y * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    rep["file"] = os.path.abspath(dst)
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--mode", choices=MODES, default="compressor")
    ap.add_argument("--threshold-db", type=float, default=-18.0)
    ap.add_argument("--ratio", type=float, default=4.0)
    ap.add_argument("--knee-db", type=float, default=6.0)
    ap.add_argument("--attack-ms", type=float, default=5.0)
    ap.add_argument("--release-ms", type=float, default=120.0)
    ap.add_argument("--makeup-db", type=float, default=0.0)
    ap.add_argument("--log-csv")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    rep = render(a.ffmpeg, a.src, a.dst, mode=a.mode, threshold_db=a.threshold_db,
                 ratio=a.ratio, knee_db=a.knee_db, attack_ms=a.attack_ms,
                 release_ms=a.release_ms, makeup_db=a.makeup_db, log_csv=a.log_csv)
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
