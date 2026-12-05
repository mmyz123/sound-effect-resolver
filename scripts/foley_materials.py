#!/usr/bin/env python3
"""Parametric foley synthesis driven by surface, action and force.

Unlike a fixed recipe bank, this exposes the physical knobs a foley artist
thinks in (surface, footware, force) and expands them deterministically. Pure
numpy + stdlib, no model and no audio assets. The result is a designed foley
texture, not a field recording.
"""
import argparse
import hashlib
import json
import math
import os
import sys
import wave

import numpy as np

SR = 44100
SURFACES = {
    "concrete": {"res_hz": 1800, "q": 1.2, "decay_ms": 95, "thump_hz": 90, "noise": 0.55},
    "wood": {"res_hz": 900, "q": 3.0, "decay_ms": 150, "thump_hz": 130, "noise": 0.35},
    "metal": {"res_hz": 3200, "q": 7.0, "decay_ms": 420, "thump_hz": 210, "noise": 0.25},
    "gravel": {"res_hz": 2600, "q": 0.7, "decay_ms": 75, "thump_hz": 70, "noise": 0.85},
    "carpet": {"res_hz": 520, "q": 0.8, "decay_ms": 45, "thump_hz": 60, "noise": 0.50},
    "water": {"res_hz": 1400, "q": 0.9, "decay_ms": 200, "thump_hz": 110, "noise": 0.70},
    "glass": {"res_hz": 5200, "q": 11.0, "decay_ms": 520, "thump_hz": 300, "noise": 0.20},
    "snow": {"res_hz": 700, "q": 0.5, "decay_ms": 35, "thump_hz": 50, "noise": 0.90},
}
SHOES = {
    "bare": {"click": 0.05, "lp": 7000},
    "sneaker": {"click": 0.18, "lp": 9000},
    "leather": {"click": 0.42, "lp": 12000},
    "boot": {"click": 0.55, "lp": 8000},
}
ACTIONS = ("footstep", "impact", "drop", "scrape", "scuff")


def _bandpass(x, sr, f0, q):
    n = 1 << (max(1, len(x)) - 1).bit_length()
    sp = np.fft.rfft(x, n)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    bw = max(f0 / max(0.1, q), 40.0)
    mask = np.exp(-0.5 * ((freqs - f0) / (bw * 0.5)) ** 2)
    return np.fft.irfft(sp * mask, n)[:len(x)]


def _onepole_lp(x, sr, cutoff):
    a = math.exp(-2 * math.pi * cutoff / sr)
    out = np.empty_like(x)
    acc = 0.0
    for i, v in enumerate(x):
        acc = a * acc + (1 - a) * v
        out[i] = acc
    return out


def synth(surface="concrete", action="footstep", force=0.7, shoe="sneaker",
          seed=1, sr=SR, duration_ms=None):
    if surface not in SURFACES:
        raise ValueError("unknown surface: " + surface)
    if action not in ACTIONS:
        raise ValueError("unknown action: " + action)
    p = SURFACES[surface]
    sh = SHOES.get(shoe, SHOES["sneaker"])
    rng = np.random.default_rng(int(seed))
    f = max(0.05, min(1.0, float(force)))
    if duration_ms is None:
        duration_ms = 260 if action in ("footstep", "impact", "drop") else 600
    n = max(256, int(sr * duration_ms / 1000.0))
    t = np.arange(n, dtype=np.float64) / sr
    noise = rng.standard_normal(n)

    # transient: very short broadband attack
    atk_ms = 6 if action != "scrape" else 40
    atk = np.exp(-t / (atk_ms / 1000.0)) * noise

    # body resonance with material-specific centre frequency and decay
    decay = (p["decay_ms"] / 1000.0) * (0.6 + 0.7 * f)
    body = _bandpass(noise, sr, p["res_hz"] * (0.9 + 0.2 * f), p["q"])
    body *= np.exp(-t / max(decay, 0.01))

    # low thump from the impact
    f0 = p["thump_hz"] * (0.85 + 0.3 * f)
    phase = 2 * math.pi * (f0 * 1.8 * t - 0.4 * f0 * t * t / max(t[-1], 1e-6))
    thump = np.sin(phase) * np.exp(-t / 0.045) * (1 - p["noise"])

    out = atk * (0.35 + 0.5 * sh["click"]) + body * p["noise"] * 1.4 + thump

    if action == "scrape":
        mod = 0.55 + 0.45 * np.sin(2 * math.pi * (5 + 7 * f) * t)
        out = _bandpass(noise * mod, sr, p["res_hz"], p["q"] * 0.6) * (0.5 + f)
        out *= np.minimum(1.0, t / 0.02) * np.minimum(1.0, (t[-1] - t) / 0.05)
    elif action == "scuff":
        out = _bandpass(noise, sr, p["res_hz"] * 0.7, 0.8)
        out *= np.exp(-t / (0.12 + 0.1 * f)) * np.minimum(1.0, t / 0.01)
    elif action == "drop":
        for k, delay in enumerate((0.11, 0.19, 0.245)):
            i = int(delay * sr)
            if i < n:
                out[i:] += thump[:n - i] * (0.45 ** (k + 1))
                out[i:] += body[:n - i] * (0.35 ** (k + 1)) * p["noise"]

    out = _onepole_lp(out, sr, sh["lp"])
    peak = float(np.max(np.abs(out)))
    if peak > 1e-8:
        out = out / peak * (0.6 + 0.35 * f)
    fade = min(256, n // 10)
    out[:fade] *= np.linspace(0, 1, fade)
    out[-fade:] *= np.linspace(1, 0, fade)
    return out, sr


def write_wav(path, sig, sr):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def render(out, surface, action, force, shoe, seed, duration_ms=None):
    sig, sr = synth(surface, action, force, shoe, seed, duration_ms=duration_ms)
    sha = write_wav(out, sig, sr)
    params = {"surface": surface, "action": action, "force": force, "shoe": shoe,
              "seed": seed, "duration_ms": duration_ms or round(len(sig) / sr * 1000, 1),
              "surface_profile": SURFACES[surface], "sr": sr}
    return {"ok": True, "file": os.path.abspath(out), "sha256": sha,
            "samples": len(sig), "params": params,
            "note": "designed foley texture, not a field recording"}


def sweep(out_dir, axis, values, surface="concrete", action="footstep",
          shoe="sneaker", seed=1):
    if axis not in ("force", "surface", "action", "shoe", "seed"):
        return {"ok": False, "error": "UNSUPPORTED_AXIS", "axis": axis,
                "allowed": ["force", "surface", "action", "shoe", "seed"]}
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    for v in values:
        kw = {"surface": surface, "action": action, "force": 0.7, "shoe": shoe, "seed": seed}
        kw[axis] = v
        name = "%s_%s" % (axis, str(v).replace(".", "p"))
        r = render(os.path.join(out_dir, name + ".wav"), **kw)
        rows.append({"value": v, "file": r["file"], "sha256": r["sha256"]})
    return {"ok": True, "axis": axis, "count": len(rows), "items": rows,
            "out_dir": os.path.abspath(out_dir)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("render")
    p.add_argument("--out", required=True); p.add_argument("--surface", default="concrete",
                    choices=sorted(SURFACES)); p.add_argument("--action", default="footstep",
                    choices=ACTIONS); p.add_argument("--force", type=float, default=0.7)
    p.add_argument("--shoe", default="sneaker", choices=sorted(SHOES))
    p.add_argument("--seed", type=int, default=1); p.add_argument("--duration-ms", type=int)
    p = sub.add_parser("sweep"); p.add_argument("--out-dir", required=True)
    p.add_argument("--axis", required=True); p.add_argument("--values", nargs="+", required=True)
    p.add_argument("--surface", default="concrete", choices=sorted(SURFACES))
    p.add_argument("--action", default="footstep", choices=ACTIONS)
    p.add_argument("--shoe", default="sneaker", choices=sorted(SHOES))
    p.add_argument("--seed", type=int, default=1)
    sub.add_parser("list").add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "render":
        r = render(a.out, a.surface, a.action, a.force, a.shoe, a.seed, a.duration_ms)
    elif a.cmd == "sweep":
        vals = [float(x) if a.axis == "force" else (int(x) if a.axis == "seed" else x)
                for x in a.values]
        r = sweep(a.out_dir, a.axis, vals, a.surface, a.action, a.shoe, a.seed)
    else:
        r = {"ok": True, "surfaces": sorted(SURFACES), "shoes": sorted(SHOES),
             "actions": list(ACTIONS)}
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
