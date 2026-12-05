#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Consume measured HRTF datasets for binaural rendering.

The built-in spatializer is an analytic approximation (ITD/ILD + pinna EQ).
This module adds the real-data path: a dataset is a folder of left/right HRIR
WAV pairs plus a manifest.json, in any sample rate. The nearest (or angularly
interpolated) pair is FFT-convolved with a mono source to produce binaural
output. When no dataset is installed, `place` falls back to the analytic
renderer so existing calls keep working.

Dataset format (hrir/ directory):
  manifest.json:
    {"sr": 48000, "description": "CIPIC subject 003, measured",
     "positions": [
       {"az": -45, "el": 0, "left": "L_m45_p0.wav", "right": "R_m45_p0.wav"},
       ...
     ]}
  Each WAV is a single-channel impulse response. Any length / sample rate is
  accepted; both are resampled to the dataset rate at load time only if needed.

Commands:
  probe   [--dir DIR]                    # inspect a dataset, no audio needed
  demo    --out DIR [--positions N]      # SYNTHETIC HRIR set from analytic model
  place   SRC --out DST --azimuth DEG [--elevation DEG] [--dir DIR]
          [--interpolate] [--room NAME] [--seed N]
  report  SRC --azimuth DEG [--dir DIR]  # measurements only, no file
"""
import argparse
import hashlib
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

DEFAULT_DIR = os.environ.get(
    "SFX_HRTF_DIR", os.path.join(os.path.dirname(HERE), "library", "hrtf"))
MAX_HRIR = 4096
SPEED_OF_SOUND = 343.0
EAR_RADIUS_M = 0.0875
MAX_ITD_MS = 1000.0 * EAR_RADIUS_M / SPEED_OF_SOUND


def _read_wav_mono(path):
    """Read a PCM WAV as float64 mono (no ffmpeg dependency for HRIRs)."""
    with wave.open(path, "rb") as w:
        ch, width, sr, n = (w.getnchannels(), w.getsampwidth(),
                            w.getframerate(), w.getnframes())
        raw = w.readframes(n)
    if width == 2:
        a = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif width == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif width == 4:
        a = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError("unsupported HRIR sample width: %d" % width)
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


def _resample(x, sr_from, sr_to):
    if sr_from == sr_to:
        return x
    n = max(1, int(round(len(x) * sr_to / float(sr_from))))
    src = np.arange(len(x), dtype=np.float64)
    dst = np.linspace(0, max(0, len(x) - 1), n)
    return np.interp(dst, src, x)


def load_dataset(directory=None):
    """Load a manifest + all HRIR pairs. Returns a dict or None if absent."""
    directory = directory or DEFAULT_DIR
    manifest = os.path.join(directory, "manifest.json")
    if not os.path.isfile(manifest):
        return None
    doc = json.load(open(manifest, encoding="utf-8"))
    sr = int(doc.get("sr") or 48000)
    pairs = []
    for pos in doc.get("positions", []):
        lp = os.path.join(directory, str(pos["left"]))
        rp = os.path.join(directory, str(pos["right"]))
        if not (os.path.isfile(lp) and os.path.isfile(rp)):
            continue
        left, lsr = _read_wav_mono(lp)
        right, rsr = _read_wav_mono(rp)
        left = _resample(left, lsr, sr)[:MAX_HRIR]
        right = _resample(right, rsr, sr)[:MAX_HRIR]
        n = min(len(left), len(right))
        pairs.append({"az": float(pos.get("az", 0.0)),
                      "el": float(pos.get("el", 0.0)),
                      "left": left[:n], "right": right[:n],
                      "files": [os.path.basename(lp), os.path.basename(rp)]})
    if not pairs:
        return None
    pairs.sort(key=lambda p: (p["az"], p["el"]))
    return {"dir": os.path.abspath(directory), "sr": sr,
            "description": doc.get("description", ""),
            "measured": bool(doc.get("measured", True)),
            "positions": pairs,
            "sha256": hashlib.sha256(open(manifest, "rb").read()).hexdigest()[:16]}


def probe(directory=None):
    ds = load_dataset(directory)
    if not ds:
        return {"ok": False, "error": "NO_DATASET",
                "dir": os.path.abspath(directory or DEFAULT_DIR),
                "hint": "place a manifest.json + HRIR WAV pairs there, or run `demo`"}
    azs = sorted({p["az"] for p in ds["positions"]})
    els = sorted({p["el"] for p in ds["positions"]})
    return {"ok": True, "dir": ds["dir"], "sr": ds["sr"],
            "description": ds["description"], "measured": ds["measured"],
            "pair_count": len(ds["positions"]), "azimuths": azs,
            "elevations": els, "manifest_sha256": ds["sha256"],
            "note": "SYNTHETIC dataset — not measured" if not ds["measured"]
                    else "measured HRIR dataset"}


def _angular_distance(a, b, period=360.0):
    d = abs(float(a) - float(b)) % period
    return min(d, period - d)


def select_pair(ds, azimuth, elevation, interpolate=False):
    """Pick one HRIR pair, or blend up to four neighbours by angular weight."""
    positions = ds["positions"]
    az = float(azimuth)
    el = float(elevation)
    if not interpolate:
        best = min(positions, key=lambda p: (_angular_distance(p["az"], az) +
                                             _angular_distance(p["el"], el)))
        return {"left": best["left"], "right": best["right"],
                "sources": [p["files"] for p in [best]],
                "azimuth_deg": best["az"], "elevation_deg": best["el"],
                "weights": [1.0]}

    def score(p):
        da = _angular_distance(p["az"], az) / 45.0
        de = _angular_distance(p["el"], el) / 45.0
        return math.sqrt(da * da + de * de)

    nearest = sorted(positions, key=score)[:4]
    weights = [1.0 / max(1e-6, score(p) ** 2 + 1e-3) for p in nearest]
    total = sum(weights)
    weights = [w / total for w in weights]
    n = min(min(len(p["left"]), len(p["right"])) for p in nearest)
    left = sum(w * p["left"][:n] for w, p in zip(weights, nearest))
    right = sum(w * p["right"][:n] for w, p in zip(weights, nearest))
    return {"left": left, "right": right,
            "sources": [p["files"] for p in nearest],
            "azimuth_deg": round(sum(w * p["az"] for w, p in zip(weights, nearest)), 2),
            "elevation_deg": round(sum(w * p["el"] for w, p in zip(weights, nearest)), 2),
            "weights": [round(w, 4) for w in weights]}


def _fft_convolve(x, h):
    n = len(x) + len(h) - 1
    size = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(h, size), size)[:n]


def make_demo(out_dir, positions=12, sr=48000):
    """Generate a clearly-labelled SYNTHETIC HRIR set for pipeline testing."""
    os.makedirs(out_dir, exist_ok=True)
    azs = np.linspace(-90, 90, max(3, int(positions)))
    rows = []
    n = 1024
    t = np.arange(n, dtype=np.float64)
    base_env = np.exp(-t / (sr * 0.0045))
    for i, az in enumerate(azs):
        a = int(round(az))
        tag = ("m%d" % abs(a)) if a < 0 else ("p%d" % a)
        lp, rp = "L_%s_p0.wav" % tag, "R_%s_p0.wav" % tag
        side = math.sin(math.radians(a))  # +1 = source at right ear
        itd = int(round(MAX_ITD_MS * abs(side) * sr / 1000.0))
        # Near ear leads; far ear is delayed and low-pass shadowed.
        rng = np.random.default_rng(i * 31 + 7)
        kernel = base_env * (0.65 * np.hanning(n) + 0.35 * rng.standard_normal(n))
        near = kernel.copy()
        far = np.zeros_like(kernel)
        if itd < n:
            far[itd:] = kernel[:n - itd]
        # One-pole low-pass on the far ear (head shadow).
        fc = 7800.0 - 6100.0 * abs(side)
        alpha = math.exp(-2.0 * math.pi * fc / sr)
        shadow = np.zeros_like(far)
        acc = 0.0
        for j in range(len(far)):
            acc = alpha * acc + (1.0 - alpha) * far[j]
            shadow[j] = acc
        far = 0.55 * far + 0.45 * shadow
        left, right = (far, near) if side >= 0 else (near, far)
        for name, ir in ((lp, left), (rp, right)):
            path = os.path.join(out_dir, name)
            peak = max(1e-9, float(np.max(np.abs(ir))))
            pcm = np.clip(ir / peak * 0.9 * 32767.0, -32768, 32767).astype("<i2")
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(sr)
                w.writeframes(pcm.tobytes())
        rows.append({"az": a, "el": 0, "left": lp, "right": rp})
    doc = {"sr": sr, "measured": False,
           "description": "SYNTHETIC analytic HRIR set — for testing only, NOT measured HRTF",
           "positions": rows}
    manifest = os.path.join(out_dir, "manifest.json")
    with open(manifest, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return probe(out_dir)


def render(ffmpeg, src, dst, azimuth, elevation=0.0, directory=None,
           interpolate=False, room="none", seed=0):
    """Render a mono source to binaural WAV using the loaded dataset."""
    ds = load_dataset(directory)
    sig, sr = IA.decode(ffmpeg, src, 48000)
    used_analytic = False
    if ds and ds["sr"] != sr:
        return {"ok": False, "error": "SR_MISMATCH",
                "dataset_sr": ds["sr"], "source_sr": sr}
    if ds:
        pair = select_pair(ds, azimuth, elevation, interpolate)
        left = _fft_convolve(sig, pair["left"])
        right = _fft_convolve(sig, pair["right"])
        sources = pair["sources"]
        weights = pair["weights"]
        az_eff = pair["azimuth_deg"]
        el_eff = pair["elevation_deg"]
    else:
        import spatialize as SP
        left, right, _ = SP.render(sig, sr, azimuth, elevation, room=room, seed=seed)
        used_analytic = True
        sources, weights = [], []
        az_eff, el_eff = float(azimuth), float(elevation)

    n = min(len(left), len(right))
    peak = max(float(np.max(np.abs(left[:n]))), float(np.max(np.abs(right[:n]))), 1e-9)
    gain = min(1.0, 0.98 / peak)
    data = np.stack([left[:n] * gain, right[:n] * gain], axis=1)
    pcm = np.clip(data * 32767.0, -32768, 32767).astype("<i2")
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with wave.open(dst, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"ok": True, "file": os.path.abspath(dst), "sr": sr, "samples": n,
            "seconds": round(n / sr, 4),
            "sha256": hashlib.sha256(open(dst, "rb").read()).hexdigest()[:16],
            "mode": "analytic_fallback" if used_analytic else
                    ("measured_hrtf" if ds and ds["measured"] else "synthetic_hrtf"),
            "azimuth_deg": az_eff, "elevation_deg": el_eff,
            "interpolated": bool(interpolate and ds),
            "hrir_sources": sources, "hrir_weights": weights,
            "dataset": ds["dir"] if ds else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe")
    p.add_argument("--dir", default=None)

    d = sub.add_parser("demo")
    d.add_argument("--out", required=True)
    d.add_argument("--positions", type=int, default=12)
    d.add_argument("--sr", type=int, default=48000)

    p = sub.add_parser("place")
    p.add_argument("src")
    p.add_argument("--out", required=True)
    p.add_argument("--azimuth", type=float, required=True)
    p.add_argument("--elevation", type=float, default=0.0)
    p.add_argument("--dir", default=None)
    p.add_argument("--interpolate", action="store_true")
    p.add_argument("--room", default="none")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--ffmpeg", default="ffmpeg")

    p = sub.add_parser("report")
    p.add_argument("src")
    p.add_argument("--azimuth", type=float, required=True)
    p.add_argument("--elevation", type=float, default=0.0)
    p.add_argument("--dir", default=None)
    p.add_argument("--interpolate", action="store_true")
    p.add_argument("--ffmpeg", default="ffmpeg")

    a = ap.parse_args(argv)
    if a.cmd == "probe":
        out = probe(a.dir)
    elif a.cmd == "demo":
        out = make_demo(a.out, a.positions, a.sr)
    else:
        ds = load_dataset(a.dir)
        if not ds:
            import spatialize as SP
            sig, sr = IA.decode(a.ffmpeg, a.src, 48000)
            _, _, rep = SP.render(sig, sr, a.azimuth, a.elevation, room="none", seed=0)
            out = {"ok": True, "mode": "analytic_fallback", "cues": rep}
        else:
            pair = select_pair(ds, a.azimuth, a.elevation, a.interpolate)
            out = {"ok": True, "mode": "hrtf", "dataset": ds["dir"],
                   "azimuth_deg": pair["azimuth_deg"],
                   "elevation_deg": pair["elevation_deg"],
                   "weights": pair["weights"], "sources": pair["sources"]}
        if a.cmd == "place":
            out = render(a.ffmpeg, a.src, a.out, a.azimuth, a.elevation,
                         a.dir, a.interpolate, a.room, a.seed)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
