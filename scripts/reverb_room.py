#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shoebox-room impulse responses and convolution reverb, numpy-only.

Generates a physically parameterized RIR (image-source method with
Sabine-derived wall reflection coefficient + a deterministic diffuse tail),
then convolves a sound effect with it. Useful for placing a dry library clip
into a bathroom, hall, church, tunnel or basement without a sampled IR and
without a convolution plugin.

Commands:
  rir     --room hall --out hall.wav [--rt60 1.8] [--sr 48000]
  apply   SRC --out DST --room small [--wet 0.25] [--dry 1.0]
  audit   SRC --room hall            # predicted RT60 / early energy only
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SPEED_OF_SOUND = 343.0
PRESETS = {
    "bathroom": {"dims": (2.2, 1.8, 2.5), "rt60": 0.55},
    "small": {"dims": (3.4, 2.8, 2.6), "rt60": 0.38},
    "studio": {"dims": (5.5, 4.2, 3.0), "rt60": 0.30},
    "hall": {"dims": (18.0, 14.0, 8.0), "rt60": 1.80},
    "church": {"dims": (28.0, 18.0, 12.0), "rt60": 3.20},
    "tunnel": {"dims": (5.0, 5.0, 40.0), "rt60": 2.40},
    "basement": {"dims": (5.0, 4.0, 2.4), "rt60": 0.65},
}


def decode(ffmpeg, path, sr):
    cmd = [ffmpeg, "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr),
           "-f", "f32le", "-"]
    p = subprocess.run(cmd, capture_output=True)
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
    return {"file": os.path.abspath(path), "samples": len(x),
            "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]}


def _reflection_coeff(dims, rt60):
    """Sabine: alpha = 0.161*V / (S*RT60); R = sqrt(1-alpha)."""
    a, b, c = dims
    volume = a * b * c
    surface = 2 * (a * b + b * c + a * c)
    alpha = min(0.95, max(0.01, 0.161 * volume / (surface * max(rt60, 0.05))))
    return math.sqrt(1.0 - alpha), alpha


def rir(dims, rt60, sr=48000, source=(1.0, 1.0, 1.5), mic=None,
        max_order=5, diffusion=0.45, seed=0, tail_extra=0.15):
    """Generate a mono RIR. Returns (samples, report)."""
    dims = tuple(float(v) for v in dims)
    if len(dims) != 3 or min(dims) <= 0:
        raise ValueError("dims must be 3 positive numbers")
    if mic is None:
        mic = (dims[0] * 0.68, dims[1] * 0.55, dims[2] * 0.5)
    source = tuple(float(v) for v in source)
    mic = tuple(float(v) for v in mic)
    refl, alpha = _reflection_coeff(dims, rt60)
    n_seconds = rt60 * (1.0 + tail_extra) + max(dims) / SPEED_OF_SOUND + 0.05
    n = int(sr * n_seconds)
    out = np.zeros(n, dtype=np.float64)
    max_delay = 0
    images = 0
    for ix in range(-max_order, max_order + 1):
        for iy in range(-max_order, max_order + 1):
            for iz in range(-max_order, max_order + 1):
                order = abs(ix) + abs(iy) + abs(iz)
                if order > max_order:
                    continue
                pos = [((2 * k * L) + (s if k >= 0 else -s))
                       for k, L, s in zip((ix, iy, iz), dims, source)]
                dx = pos[0] - mic[0]
                dy = pos[1] - mic[1]
                dz = pos[2] - mic[2]
                dist = math.sqrt(dx * dx + dy * dy + dz * dz)
                if dist < 0.05:
                    continue
                delay = int(round(dist / SPEED_OF_SOUND * sr))
                if delay >= n:
                    continue
                gain = (refl ** order) / (4.0 * math.pi * dist)
                if order == 0:
                    gain *= 1.0
                out[delay] += gain
                max_delay = max(max_delay, delay)
                images += 1

    # Deterministic diffuse tail: exponentially decaying noise, low-passed.
    rng = np.random.default_rng(seed)
    noise = rng.standard_normal(n)
    decay = np.exp(-6.9078 * np.arange(n) / (sr * max(rt60, 0.05)))
    tail_start = int(sr * max(0.004, 0.012 * (1.0 - diffusion)))
    decay[:tail_start] = 0.0
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    lp = 1.0 / np.sqrt(1.0 + (freqs / 6500.0) ** 2)
    tail = np.fft.irfft(np.fft.rfft(noise) * lp, n) * decay
    tail_gain = diffusion * 0.008 / max(np.sqrt(np.mean(tail ** 2)), 1e-9)
    out += tail * tail_gain
    peak = float(np.max(np.abs(out))) or 1.0
    out /= peak
    report = {
        "dims_m": list(dims), "rt60_target_s": rt60, "sr": sr,
        "image_sources": images, "max_delay_ms": round(max_delay / sr * 1000, 2),
        "samples": n, "seconds": round(n / sr, 3),
        "wall_absorption": round(alpha, 4),
        "reflection_coefficient": round(refl, 4),
        "diffusion": diffusion, "seed": seed,
    }
    return out, report


def convolve(x, h):
    """Zero-phase-lag FFT convolution, trimmed to len(x)+len(h)-1."""
    n = len(x) + len(h) - 1
    size = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(h, size), size)[:n]


def apply_reverb(x, sr, impulse, dry=1.0, wet=0.25, normalize=True):
    tail = convolve(x, impulse)
    # Keep the decay tail: pad the dry signal instead of truncating the wet one.
    padded = np.pad(x, (0, max(0, len(tail) - len(x))))
    out = dry * padded + wet * tail
    if normalize:
        peak = float(np.max(np.abs(out)))
        src_peak = float(np.max(np.abs(x))) if len(x) else 0.0
        if peak > 1e-9 and src_peak > 1e-9:
            out = out * (min(0.98, src_peak) / peak)
    return out


def _resolve_preset(name):
    if name in PRESETS:
        return PRESETS[name]["dims"], PRESETS[name]["rt60"]
    if name == "custom":
        return None, None
    raise ValueError("unknown room: %s (choose %s or custom)" %
                     (name, ",".join(sorted(PRESETS))))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["rir", "apply", "audit"])
    ap.add_argument("src", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--room", default="small")
    ap.add_argument("--dims", help="custom L,W,H in metres, e.g. 6,5,3")
    ap.add_argument("--rt60", type=float)
    ap.add_argument("--sr", type=int, default=48000)
    ap.add_argument("--max-order", type=int, default=5)
    ap.add_argument("--diffusion", type=float, default=0.45)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--wet", type=float, default=0.25)
    ap.add_argument("--dry", type=float, default=1.0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)

    if a.command != "rir" and not a.src:
        ap.error("%s needs a source file" % a.command)
    if a.command == "rir" and not a.out:
        ap.error("rir needs --out")
    if a.command == "apply" and not a.out:
        ap.error("apply needs --out")

    dims, rt60 = (None, None) if a.dims else _resolve_preset(a.room)
    if a.dims:
        dims = tuple(float(v) for v in a.dims.split(","))
        if len(dims) != 3:
            ap.error("--dims needs L,W,H")
        rt60 = a.rt60 or 0.5
    if rt60 is None:
        rt60 = a.rt60 or PRESETS[a.room]["rt60"]
    if a.rt60:
        rt60 = a.rt60

    h, rep = rir(dims, rt60, a.sr, max_order=a.max_order,
                 diffusion=a.diffusion, seed=a.seed)
    if a.command == "rir":
        rep["output"] = write_wav(a.out, h, a.sr)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    x = decode(a.ffmpeg, a.src, a.sr)
    rep["input_samples"] = len(x)
    rep["wet"] = a.wet
    rep["dry"] = a.dry
    if a.command == "audit":
        rep["tail_energy_ratio"] = round(
            float(np.sum(h[int(a.sr * 0.08):]) / max(np.sum(h), 1e-9)), 4)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    y = apply_reverb(x, a.sr, h, a.dry, a.wet)
    rep["output"] = write_wav(a.out, y, a.sr)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
