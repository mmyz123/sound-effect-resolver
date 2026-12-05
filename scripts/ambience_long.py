#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Long-form, seamless procedural ambience beds (30s - 10min, any length).

soundscape.py decomposes a scene into bank clips and is limited by clip length
and repeat artefacts. This module synthesizes a continuous bed directly:
  - a coloured-noise base shaped by an amplitude envelope (fade in/out for
    non-looping, or a periodic envelope for seamless looping),
  - sparse discrete events (drips, chirps, gusts, clicks) with a configurable
    density curve, placed deterministically by seed,
  - optional slow LFO modulation for a living, non-static texture.
All in numpy, offline, byte-reproducible for a given seed.

Commands:
  render --preset rain --out bed.wav [--duration 180] [--loop] [--seed N]
         [--density 0.6] [--lufs -20] [--sr 48000]
  presets                       # list available beds
  report --preset rain --duration 180   # design only, no audio
"""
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

SR = 48000
# preset: (noise colour, base cutoff, event kind, event rate/s, lfo hz)
PRESETS = {
    "rain":      ("brown", 6200, "drip",   1.8, 0.07),
    "wind":      ("pink",  1400, "gust",   0.4, 0.05),
    "ocean":     ("brown",  900, "wave",   0.25, 0.08),
    "stream":    ("pink",  7800, "bubble", 2.5, 0.11),
    "forest":    ("pink",  4200, "chirp",  0.7, 0.09),
    "night":     ("brown", 5200, "cricket", 1.2, 0.13),
    "fire":      ("brown", 3800, "crackle",3.0, 0.17),
    "city":      ("pink",  2200, "click",  0.5, 0.06),
    "cave":      ("brown",  700, "drip",   0.3, 0.04),
    "fan":       ("pink",  2600, "none",   0.0, 0.02),
}


def _coloured_noise(n, colour, rng):
    w = rng.standard_normal(n)
    if colour == "white":
        return w
    if colour == "pink":
        # Voss-McCartney style: cascade of one-pole low-passes.
        y = np.zeros(n)
        acc = 0.0
        for i in range(n):
            acc = 0.98 * acc + 0.02 * w[i]
            y[i] = 0.6 * w[i] + 2.0 * acc
        return y / max(1e-9, np.std(y))
    if colour == "brown":
        y = np.cumsum(w)
        y -= np.mean(y)
        return y / max(1e-9, np.std(y))
    raise ValueError("unknown colour: %s" % colour)


def _lowpass(x, sr, cutoff):
    if cutoff >= sr / 2 - 1:
        return x
    size = 1 << (len(x) - 1).bit_length()
    X = np.fft.rfft(x, size)
    f = np.fft.rfftfreq(size, 1.0 / sr)
    H = 1.0 / np.sqrt(1.0 + (f / cutoff) ** 4)
    return np.fft.irfft(X * H, size)[:len(x)]


def _event(kind, i, sr, rng):
    """Return a short event waveform (seconds-scale) for discrete details."""
    dur = {"drip": 0.05, "gust": 0.7, "wave": 1.5, "bubble": 0.03,
           "chirp": 0.09, "cricket": 0.04, "crackle": 0.02, "click": 0.012}.get(kind, 0.05)
    n = max(8, int(sr * dur))
    t = np.arange(n) / sr
    if kind == "drip":
        f = 900 + 500 * rng.random()
        return np.sin(2 * np.pi * f * t) * np.exp(-t * 55) * 0.6
    if kind == "gust":
        return rng.standard_normal(n) * np.hanning(n) * 0.7
    if kind == "wave":
        return rng.standard_normal(n) * np.hanning(n) ** 2 * 0.5
    if kind == "bubble":
        f = 1400 + 1600 * rng.random()
        return np.sin(2 * np.pi * f * t * (1 + 0.3 * t)) * np.exp(-t * 90) * 0.4
    if kind in ("chirp", "cricket"):
        f0 = 2200 + 1600 * rng.random()
        f1 = f0 * (1.4 if kind == "chirp" else 1.05)
        phase = 2 * np.pi * np.cumsum(np.linspace(f0, f1, n)) / sr
        return np.sin(phase) * np.hanning(n) * 0.35
    if kind == "crackle":
        return rng.standard_normal(n) * np.exp(-t * 220) * 0.8
    return rng.standard_normal(n) * np.exp(-t * 160) * 0.3


def _envelope(n, sr, loop, fade_s=1.0):
    if loop:
        return np.ones(n)
    f = int(min(n // 2, sr * fade_s))
    env = np.ones(n)
    if f > 0:
        env[:f] = np.sin(np.linspace(0, np.pi / 2, f)) ** 2
        env[-f:] = env[:f][::-1]
    return env


def build_design(preset, duration_s, loop, density, seed, lufs, sr):
    if preset not in PRESETS:
        raise ValueError("unknown preset %r; known: %s" % (preset, ", ".join(PRESETS)))
    colour, cutoff, event, rate, lfo_hz = PRESETS[preset]
    n = int(max(1.0, float(duration_s)) * sr)
    return {"preset": preset, "duration_s": round(n / sr, 3), "loop": bool(loop),
            "seed": seed, "density": density, "lufs_target": lufs, "sr": sr,
            "noise_colour": colour, "base_cutoff_hz": cutoff,
            "event_kind": event, "event_rate_per_s": round(rate * density, 3),
            "lfo_hz": lfo_hz, "deterministic": True}


def render(design, out):
    sr = design["sr"]
    n = int(design["duration_s"] * sr)
    rng = np.random.default_rng(design["seed"])
    colour, cutoff = design["noise_colour"], design["base_cutoff_hz"]
    base = _lowpass(_coloured_noise(n, colour, rng), sr, cutoff)
    base /= max(1e-9, np.std(base))
    # Slow LFO: sum of two incommensurate sines for a non-repeating living feel.
    t = np.arange(n) / sr
    lfo = 1.0 + 0.18 * np.sin(2 * np.pi * design["lfo_hz"] * t) + \
               0.10 * np.sin(2 * np.pi * design["lfo_hz"] * 1.618 * t)
    env = _envelope(n, sr, design["loop"])
    sig = base * lfo * env

    kind = design["event_kind"]
    rate = design["event_rate_per_s"]
    if kind != "none" and rate > 0:
        count = int(rate * design["duration_s"])
        for i in range(count):
            at = int(rng.random() * max(1, n - int(sr * 2.0)))
            ev = _event(kind, i, sr, rng) * (0.7 + 0.6 * rng.random())
            end = min(n, at + len(ev))
            sig[at:end] += ev[:end - at] * env[at:end]

    # Loop seam: crossfade the first/last 250 ms so the bed repeats cleanly.
    seam_n = int(sr * 0.25)
    if design["loop"] and n > 2 * seam_n:
        head = sig[:seam_n].copy()
        tail = sig[-seam_n:].copy()
        w = np.linspace(0, 1, seam_n)
        sig[:seam_n] = head * w + tail * (1 - w)
        sig[-seam_n:] = tail * w + head * (1 - w)

    # Normalize to a conservative peak (LUFS target is a planning field, not
    # measured here; run audio_post.normalize for a strict integrated target).
    peak = max(1e-9, float(np.max(np.abs(sig))))
    sig = sig / peak * 0.89

    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"ok": True, "file": os.path.abspath(out), "design": design,
            "samples": n, "seconds": round(n / sr, 3),
            "sha256": hashlib.sha256(open(out, "rb").read()).hexdigest()[:16],
            "note": "peak-normalised, not LUFS-normalised; run audio_post for strict target"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("presets")
    p = sub.add_parser("render")
    p.add_argument("--preset", default="rain")
    p.add_argument("--out", required=True)
    p.add_argument("--duration", type=float, default=120.0)
    p.add_argument("--loop", action="store_true")
    p.add_argument("--density", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=20261203)
    p.add_argument("--lufs", type=float, default=-20.0)
    p.add_argument("--sr", type=int, default=SR)
    p = sub.add_parser("report")
    p.add_argument("--preset", default="rain")
    p.add_argument("--duration", type=float, default=120.0)
    p.add_argument("--loop", action="store_true")
    p.add_argument("--density", type=float, default=1.0)
    p.add_argument("--seed", type=int, default=20261203)
    p.add_argument("--lufs", type=float, default=-20.0)
    p.add_argument("--sr", type=int, default=SR)
    a = ap.parse_args(argv)
    if a.cmd == "presets":
        out = {"presets": [{"name": k, "colour": v[0], "events": v[2],
                            "rate_per_s": v[3]} for k, v in PRESETS.items()]}
    elif a.cmd == "report":
        out = {"ok": True, "design": build_design(a.preset, a.duration, a.loop,
                                                  a.density, a.seed, a.lufs, a.sr)}
    else:
        d = build_design(a.preset, a.duration, a.loop, a.density, a.seed, a.lufs, a.sr)
        out = render(d, a.out)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
