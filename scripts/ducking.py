#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Duck a background bed under speech or a foreground effect.

A model-free VAD approximation: short-window RMS plus spectral-flatness and
zero-crossing cues, smoothed with fast attack / slow release, drives a gain
envelope on the bed. Reports the envelope so a human can see where it moved.

  python scripts/ducking.py voice.wav music.wav --out-dir ./ducked --depth 0.65
"""

import argparse
import json
import math
import os
import subprocess
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
import sys
sys.path.insert(0, HERE)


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


def activity(x, sr, frame_ms=20.0, threshold_db=-34.0):
    frame = max(64, int(sr * frame_ms / 1000))
    n = len(x) // frame
    scores = np.zeros(n)
    for i in range(n):
        seg = x[i * frame:(i + 1) * frame]
        rms = float(np.sqrt(np.mean(seg ** 2)) + 1e-12)
        zcr = float(np.mean((seg[1:] < 0) != (seg[:-1] < 0)))
        mag = np.abs(np.fft.rfft(seg * np.hanning(len(seg)))) + 1e-12
        flat = float(np.exp(np.mean(np.log(mag))) / np.mean(mag))
        scores[i] = 20 * math.log10(rms) + min(6.0, zcr * 6.0) - flat * 3.0
    active = scores > threshold_db
    return active, scores, frame


def envelope(active, frame, sr, attack_ms=5.0, release_ms=180.0):
    """Sample-accurate gain envelope: 1 = no ducking, 1-depth = full duck."""
    n = len(active) * frame
    env = np.zeros(n)
    cur = 0.0
    up = 1.0 - math.exp(-1.0 / max(1.0, sr * attack_ms / 1000.0))
    down = 1.0 - math.exp(-1.0 / max(1.0, sr * release_ms / 1000.0))
    for i, flag in enumerate(active):
        target = 1.0 if flag else 0.0
        a = up if target > cur else down
        seg = cur + (target - cur) * (1.0 - (1.0 - a) ** frame)
        env[i * frame:(i + 1) * frame] = np.linspace(cur, seg, frame)
        cur = seg
    return env


def duck(foreground, background, sr, depth=0.65, threshold_db=-34.0):
    active, scores, frame = activity(foreground, sr, threshold_db=threshold_db)
    env = envelope(active, frame, sr)
    n = min(len(background), len(env))
    gain = 1.0 - depth * env[:n]
    bed = background[:n] * gain
    fg = foreground[:n]
    mixed = np.clip(fg + bed, -1.0, 1.0)
    ratio = float(np.sqrt(np.mean(gain ** 2)))
    return bed, mixed, {
        "frames": len(active), "active_frames": int(np.sum(active)),
        "speech_ratio": round(float(np.mean(active)), 4),
        "mean_gain": round(float(np.mean(gain)), 4),
        "rms_gain": round(ratio, 4), "depth": depth,
        "threshold_db": threshold_db, "note": "heuristic VAD, no ML model",
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("foreground")
    ap.add_argument("background")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--sr", type=int, default=48000)
    ap.add_argument("--depth", type=float, default=0.65)
    ap.add_argument("--threshold-db", type=float, default=-34.0)
    a = ap.parse_args(argv)
    fg = decode(a.ffmpeg, a.foreground, a.sr)
    bg = decode(a.ffmpeg, a.background, a.sr)
    bed, mixed, rep = duck(fg, bg, a.sr, a.depth, a.threshold_db)
    os.makedirs(a.out_dir, exist_ok=True)
    rep["ducked_bed"] = write_wav(os.path.join(a.out_dir, "ducked_bed.wav"), bed, a.sr)
    rep["mix"] = write_wav(os.path.join(a.out_dir, "ducked_mix.wav"), mixed, a.sr)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
