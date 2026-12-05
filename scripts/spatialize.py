#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Binaural spatialization for sound effects, without an HRTF dataset.

A dependency-free approximation built from the cues that actually matter for
game/VR foley: interaural time delay, interaural level difference, pinna
resonance, distance attenuation, frequency-dependent air absorption and early
room reflections. Deterministic: same input + parameters -> byte-identical WAV.

Not a substitute for measured HRTFs, but it turns a mono clip into a placement
(a sound at your left, behind you, far away, in a small room) that a plain
stereo pan cannot express.

Commands:
  place  SRC --out DST --azimuth -60 [--elevation 15] [--distance 3]
  sweep  SRC --out-dir DIR               # azimuth sweep for A/B listening
  report SRC --azimuth ...               # measurements only, no file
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

SR = 48000
SPEED_OF_SOUND = 343.0
EAR_RADIUS_M = 0.0875  # half of typical ~17.5 cm interaural distance
MAX_ITD_MS = 1000.0 * EAR_RADIUS_M / SPEED_OF_SOUND

ROOMS = {
    "none": None,
    "small": {"dims": (3.4, 2.8, 2.6), "wet": 0.22, "reflect_db": -8.0},
    "studio": {"dims": (5.5, 4.2, 3.0), "wet": 0.16, "reflect_db": -10.0},
    "hall": {"dims": (18.0, 14.0, 8.0), "wet": 0.30, "reflect_db": -6.0},
}


def decode(ffmpeg, path, sr=SR):
    """Decode any input to mono float32 at `sr`."""
    cmd = [ffmpeg, "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr),
           "-f", "f32le", "-"]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 4:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    a = np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()
    return a, sr


def write_stereo(path, left, right, sr):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    n = min(len(left), len(right))
    peak = max(float(np.max(np.abs(left[:n]))), float(np.max(np.abs(right[:n]))), 1e-9)
    scale = min(1.0, 0.98 / peak)
    data = np.stack([left[:n], right[:n]], axis=1) * scale
    pcm = np.clip(data * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"file": os.path.abspath(path), "samples": n, "seconds": round(n / sr, 4),
            "sha256": hashlib.sha256(open(path, "rb").read()).hexdigest()[:16]}


def _peak_curve(freqs, f0, gain_db, q=1.2):
    """Gaussian-in-log-frequency peaking response, zero-phase (FFT domain)."""
    g = np.zeros_like(freqs)
    pos = freqs > 0
    octaves = np.log2(freqs[pos] / f0)
    g[pos] = gain_db * np.exp(-0.5 * (octaves / (1.0 / q)) ** 2)
    return g


def _lowpass(freqs, fc, order=1):
    return 1.0 / np.sqrt(1.0 + (freqs / max(fc, 1.0)) ** (2 * order))


def _fft_eq(x, sr, db_curve=None, mult_curve=None):
    if db_curve is None and mult_curve is None:
        return x.copy()
    n = len(x)
    size = 1 << (n - 1).bit_length()
    X = np.fft.rfft(x, size)
    f = np.fft.rfftfreq(size, 1.0 / sr)
    H = np.ones_like(f)
    if db_curve is not None:
        H *= 10.0 ** (db_curve(f) / 20.0)
    if mult_curve is not None:
        H *= mult_curve(f)
    return np.fft.irfft(X * H, size)[:n]


def _fractional_delay(x, delay_samples):
    """Linear-interpolated fractional delay; positive delay = later arrival.

    y[n] = (1-frac)*x[n-i] + frac*x[n-i-1], i = floor(delay).
    The old indexing mixed x[k] with x[k-i], which collapsed the ITD at
    azimuths whose delay had a large fractional part (±45°/±60°).
    """
    if delay_samples <= 0:
        return x.copy()
    i = int(math.floor(delay_samples))
    frac = delay_samples - i
    n = len(x)
    out = np.zeros_like(x)
    if i >= n:
        return out
    out[i + 1:] = (1.0 - frac) * x[1:n - i] + frac * x[:n - i - 1]
    out[i] = (1.0 - frac) * x[0]
    return out


def early_reflections(x, sr, room, seed=0):
    """A few discrete wall reflections; keeps the direct sound dominant."""
    cfg = ROOMS.get(room)
    if not cfg:
        return np.zeros_like(x)
    dims = cfg["dims"]
    rng = np.random.default_rng(seed)
    taps = []
    for axis, size in enumerate(dims):
        for k in (1, 2):
            delay = int(sr * (2.0 * k * size) / SPEED_OF_SOUND)
            if 0 < delay < len(x) // 2:
                taps.append((delay, 10 ** (cfg["reflect_db"] / 20.0) / k))
    taps += [(int(sr * t / 1000.0), 10 ** ((cfg["reflect_db"] - 6) / 20.0))
             for t in (11, 19, 29, 41)]
    out = np.zeros_like(x)
    for delay, gain in taps:
        out[delay:] += gain * x[:len(x) - delay]
    # Tiny deterministic diffusion so reflections are not comb-only.
    tail = rng.standard_normal(len(out))
    tail = _fft_eq(tail, sr,
                   mult_curve=lambda f, c=cfg: _lowpass(f, 3500.0, 1))
    decay = np.exp(-np.arange(len(out)) / (sr * 0.12))
    out += 10 ** ((cfg["reflect_db"] - 14) / 20.0) * tail * decay
    return out * cfg["wet"]


def spatial_params(azimuth, elevation=0.0, distance=1.0):
    """Physical cue values for a source position (azimuth: -90 L .. +90 R)."""
    az = max(-180.0, min(180.0, float(azimuth)))
    el = max(-90.0, min(90.0, float(elevation)))
    d = max(0.2, float(distance))
    side = math.sin(math.radians(az))
    itd_ms = MAX_ITD_MS * side * math.cos(math.radians(el))
    att_db = -20.0 * math.log10(1.0 + 0.85 * (d - 0.2))
    return {"azimuth_deg": az, "elevation_deg": el, "distance_m": d,
            "itd_ms": round(itd_ms, 4), "distance_atten_db": round(att_db, 2),
            "side": side}


def render(sig, sr, azimuth, elevation=0.0, distance=1.0, room="none",
           head_shadow=True, seed=0):
    """Return (left, right, report) for a mono signal."""
    par = spatial_params(azimuth, elevation, distance)
    side = par["side"]
    gain = 10 ** (par["distance_atten_db"] / 20.0)
    itd_samples = par["itd_ms"] * sr / 1000.0

    # Far ear: low-pass shadow + a little extra air loss at distance.
    shadow_fc = 7800.0 - 6100.0 * abs(side) if head_shadow else 20000.0
    air_fc = max(1500.0, 16000.0 - 1500.0 * par["distance_m"])

    def far_curve(f, fc=shadow_fc, af=air_fc):
        return _lowpass(f, fc, 2) * _lowpass(f, af, 1)

    def near_curve(f, af=air_fc):
        return _lowpass(f, af, 1)

    # Pinna / concha resonance shifts upward with elevation; a rear notch
    # gives a usable front/back cue even without a measured HRTF.
    f0 = 1250.0 + 900.0 * math.sin(math.radians(par["elevation_deg"]))
    rear = abs(par["azimuth_deg"]) > 90.0

    def pinna(f, f0=f0, rear=rear):
        db = _peak_curve(f, f0, 5.0, 1.6)
        if rear:
            db -= 7.0 * np.exp(-0.5 * (np.log2(np.maximum(f, 1e-12) / 7800.0) / 0.35) ** 2)
        return db

    src = sig * gain
    if side >= 0:  # source to the right: right ear leads, left ear shadowed
        near = _fft_eq(src, sr, db_curve=pinna, mult_curve=near_curve)
        far = _fft_eq(src, sr, db_curve=lambda f: pinna(f) - 3.0,
                      mult_curve=far_curve)
        right = _fractional_delay(near, 0.0)
        left = _fractional_delay(far, itd_samples)
    else:
        near = _fft_eq(src, sr, db_curve=pinna, mult_curve=near_curve)
        far = _fft_eq(src, sr, db_curve=lambda f: pinna(f) - 3.0,
                      mult_curve=far_curve)
        left = _fractional_delay(near, 0.0)
        right = _fractional_delay(far, -itd_samples)

    refl = early_reflections(src, sr, room, seed)
    left = left + _fft_eq(refl, sr, mult_curve=far_curve if side >= 0 else near_curve)
    right = right + _fft_eq(refl, sr, mult_curve=near_curve if side >= 0 else far_curve)

    lr = float(np.sqrt(np.mean(left ** 2)))
    rr = float(np.sqrt(np.mean(right ** 2)))
    denom = lr * rr
    corr = float(np.sum(left * right) / (len(left) * denom)) if denom > 1e-12 else 0.0
    par.update({
        "ild_db": round(20 * math.log10(max(lr, 1e-9) / max(rr, 1e-9)), 2),
        "l_rms": round(lr, 5), "r_rms": round(rr, 5),
        "interaural_correlation": round(corr, 4),
        "room": room, "head_shadow": head_shadow, "seed": seed,
    })
    return left, right, par


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["place", "sweep", "report"])
    ap.add_argument("src")
    ap.add_argument("--out")
    ap.add_argument("--out-dir")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--azimuth", type=float, default=-45.0)
    ap.add_argument("--elevation", type=float, default=0.0)
    ap.add_argument("--distance", type=float, default=1.0)
    ap.add_argument("--room", choices=sorted(ROOMS), default="none")
    ap.add_argument("--no-head-shadow", action="store_true")
    ap.add_argument("--steps", type=int, default=7)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)

    sig, sr = decode(a.ffmpeg, a.src)
    if a.command == "place":
        if not a.out:
            ap.error("place needs --out")
        left, right, rep = render(sig, sr, a.azimuth, a.elevation, a.distance,
                                  a.room, not a.no_head_shadow, a.seed)
        rep["output"] = write_stereo(a.out, left, right, sr)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0

    if a.command == "sweep":
        if not a.out_dir:
            ap.error("sweep needs --out-dir")
        os.makedirs(a.out_dir, exist_ok=True)
        rows = []
        steps = max(2, a.steps)
        for i in range(steps):
            az = -90.0 + 180.0 * i / (steps - 1)
            left, right, rep = render(sig, sr, az, a.elevation, a.distance,
                                      a.room, not a.no_head_shadow, a.seed)
            dst = os.path.join(a.out_dir, "az_%+04d.wav" % int(az))
            rep["output"] = write_stereo(dst, left, right, sr)
            rows.append(rep)
        print(json.dumps({"count": len(rows), "dir": os.path.abspath(a.out_dir),
                          "positions": rows}, ensure_ascii=False, indent=2))
        return 0

    left, right, rep = render(sig, sr, a.azimuth, a.elevation, a.distance,
                              a.room, not a.no_head_shadow, a.seed)
    rep["peak_left"] = round(float(np.max(np.abs(left))), 5)
    rep["peak_right"] = round(float(np.max(np.abs(right))), 5)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
