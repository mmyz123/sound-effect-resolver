#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Granular texture tools: time stretch, pitch shift and grain clouds.

A deterministic, numpy-only alternative to heavy time-stretch libraries for
creative sound design: turn a short click into a screeching swarm, stretch a
foley take without changing its pitch, or build an ambience bed from a single
recorded leaf rustle. Not transparent audio restoration — a texture generator.

Commands:
  stretch SRC --out DST --factor 1.5
  pitch   SRC --out DST --semitones -4
  cloud   SRC --out DST --duration 8 --spread 7 --seed 3
"""

import argparse
import hashlib
import json
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inspect_audio as IA  # noqa: E402


def write_wav(path, x, sr):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak > 1e-9:
        x = x * (min(0.98, peak) / peak)
    pcm = np.clip(x * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"file": os.path.abspath(path), "samples": len(x),
            "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]}


def _resample(segment, rate):
    """Linear-interpolated resample; rate > 1 means shorter/higher."""
    if abs(rate - 1.0) < 1e-6:
        return segment.copy()
    n_out = max(1, int(len(segment) / rate))
    src_pos = np.arange(n_out, dtype=np.float64) * rate
    i = np.floor(src_pos).astype(int)
    frac = src_pos - i
    i1 = np.minimum(i + 1, len(segment) - 1)
    return segment[i] * (1 - frac) + segment[i1] * frac


def grains(sig, sr, grain_ms=80.0, hop_ms=30.0, factor=1.0, semitones=0.0,
           spread=0.0, duration_s=None, jitter_ms=0.0, seed=0):
    """Render grains. Returns (output, report).

    mode is implied: duration_s set -> cloud (random positions/pitches);
    otherwise stretch/pitch (ordered positions, fixed transposition).
    """
    sig = np.asarray(sig, dtype=np.float64)
    if len(sig) < 8:
        raise ValueError("input too short for granular processing")
    rng = np.random.default_rng(seed)
    g = max(16, int(sr * grain_ms / 1000.0))
    hop_in = max(4, int(sr * hop_ms / 1000.0))
    rate = 2.0 ** (semitones / 12.0)
    cloud = duration_s is not None

    if cloud:
        out_len = int(sr * duration_s)
        hop_out = max(4, int(hop_in * 0.6))
        n_grains = max(1, out_len // hop_out + 1)
        starts = rng.integers(0, max(1, len(sig) - g), size=n_grains)
        rates = 2.0 ** (rng.uniform(-abs(spread), abs(spread), size=n_grains) / 12.0)
    else:
        factor = max(0.2, min(5.0, float(factor)))
        n_grains = max(1, (len(sig) - g) // hop_in + 1)
        out_len = max(g, int(len(sig) * factor))
        hop_out = max(1, int(round(hop_in * factor)))
        starts = np.arange(n_grains) * hop_in
        rates = np.full(n_grains, rate)

    out = np.zeros(out_len, dtype=np.float64)
    jitter = max(0, int(sr * jitter_ms / 1000.0))
    placed = 0
    for k in range(n_grains):
        start = int(starts[k])
        if jitter:
            start = max(0, min(len(sig) - g, start + int(rng.integers(-jitter, jitter + 1))))
        segment = sig[start:start + g]
        if len(segment) < g:
            continue
        grain = _resample(segment, rates[k])
        grain = grain * np.hanning(len(grain))
        pos = k * hop_out
        if pos >= out_len:
            break
        end = min(out_len, pos + len(grain))
        out[pos:end] += grain[:end - pos]
        placed += 1

    # Normalize to the source peak so output level stays comparable.
    src_peak = float(np.max(np.abs(sig))) or 1.0
    out_peak = float(np.max(np.abs(out))) or 1.0
    out = out * (src_peak / out_peak)
    report = {"mode": "cloud" if cloud else "stretch",
              "grains": placed, "grain_ms": grain_ms, "hop_ms": hop_ms,
              "semitones": semitones, "pitch_spread_st": spread,
              "factor": factor, "seed": seed,
              "input_ms": round(len(sig) / sr * 1000, 2),
              "output_ms": round(len(out) / sr * 1000, 2),
              "deterministic": True}
    return out, report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["stretch", "pitch", "cloud"])
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--factor", type=float, default=1.5)
    ap.add_argument("--semitones", type=float, default=0.0)
    ap.add_argument("--spread", type=float, default=7.0)
    ap.add_argument("--duration", type=float, default=8.0)
    ap.add_argument("--grain-ms", type=float, default=80.0)
    ap.add_argument("--hop-ms", type=float, default=30.0)
    ap.add_argument("--jitter-ms", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)

    sig, sr = IA.decode(a.ffmpeg, a.src)
    if a.command == "stretch":
        y, rep = grains(sig, sr, a.grain_ms, a.hop_ms, factor=a.factor,
                        jitter_ms=a.jitter_ms, seed=a.seed)
    elif a.command == "pitch":
        y, rep = grains(sig, sr, a.grain_ms, a.hop_ms, semitones=a.semitones,
                        jitter_ms=a.jitter_ms, seed=a.seed)
    else:
        y, rep = grains(sig, sr, a.grain_ms, a.hop_ms, spread=a.spread,
                        duration_s=a.duration, jitter_ms=a.jitter_ms, seed=a.seed)
    rep["output"] = write_wav(a.out, y, sr)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
