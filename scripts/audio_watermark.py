#!/usr/bin/env python3
"""Deterministic reference-based fragile watermark for delivery provenance.

Embeds a pseudo-random gain pattern across 48 sub-bands and records the
pre-embedding band energies in a sidecar key. Detection compares the current
energies against that key, so it has no false positives on unrelated audio.
It is intentionally fragile: re-encoding, trimming or heavy processing invalidates it.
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

import inspect_audio as IA  # noqa: E402

FRAME = 2048
HOP = 1024
LOW_HZ, HIGH_HZ = 1200.0, 7000.0
DEFAULT_BITS = 48
DEFAULT_STRENGTH = 0.15
DEFAULT_SEED = 20261203


def _bands(sr, count):
    freqs = np.fft.rfftfreq(FRAME, 1.0 / sr)
    edges = np.linspace(LOW_HZ, min(HIGH_HZ, sr / 2 - 1), count + 1)
    groups = []
    for i in range(count):
        idx = np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0]
        if not len(idx):
            idx = np.array([int(np.argmin(np.abs(freqs - edges[i])))])
        groups.append(idx)
    return groups


def _sequence(seed, count):
    return np.where(np.random.default_rng(seed).random(count) < 0.5, -1.0, 1.0)


def _prepare(x):
    half = FRAME // 2
    mode = "reflect" if len(x) > half else "constant"
    return np.pad(np.asarray(x, dtype=np.float64), (half, half), mode=mode)


def _stft(x):
    pad = _prepare(x)
    frames = 1 + (len(pad) - FRAME) // HOP
    window = np.hanning(FRAME)
    matrix = np.empty((FRAME // 2 + 1, frames))
    for t in range(frames):
        start = t * HOP
        matrix[:, t] = np.abs(np.fft.rfft(pad[start:start + FRAME] * window))
    return matrix


def _phase(x):
    pad = _prepare(x)
    frames = 1 + (len(pad) - FRAME) // HOP
    window = np.hanning(FRAME)
    matrix = np.empty((FRAME // 2 + 1, frames), dtype=complex)
    for t in range(frames):
        start = t * HOP
        spec = np.fft.rfft(pad[start:start + FRAME] * window)
        matrix[:, t] = np.exp(1j * np.angle(spec))
    return matrix


def _istft(mag, length, phase):
    frames = mag.shape[1]
    out = np.zeros(frames * HOP + FRAME)
    weight = np.zeros_like(out)
    window = np.hanning(FRAME)
    for t in range(frames):
        start = t * HOP
        block = np.fft.irfft(mag[:, t] * phase[:, t], FRAME) * window
        out[start:start + FRAME] += block
        weight[start:start + FRAME] += window ** 2
    nz = weight > 1e-6
    result = np.zeros_like(out)
    result[nz] = out[nz] / weight[nz]
    half = FRAME // 2
    return result[half:half + length]


def _energy(mag, groups):
    return [float(np.mean(mag[idx, :] ** 2)) for idx in groups]


def embed(ffmpeg, src, dst, key=None, seed=DEFAULT_SEED,
          strength=DEFAULT_STRENGTH, bits=DEFAULT_BITS):
    sig, sr = IA.decode(ffmpeg, src, 48000)
    x = np.asarray(sig, dtype=np.float64)
    if len(x) < FRAME * 2:
        raise ValueError("audio too short to watermark")
    x = x / max(1e-9, float(np.max(np.abs(x))))
    groups = _bands(sr, bits)
    seq = _sequence(seed, bits)
    mag, phase = _stft(x), _phase(x)
    before = _energy(mag, groups)
    for i, idx in enumerate(groups):
        mag[idx, :] *= 1.0 + strength * seq[i]
    y = _istft(mag, len(x), phase)
    y = y / max(1e-9, float(np.max(np.abs(y)))) * 0.98
    diff = y - x
    snr = 20 * np.log10(max(np.sqrt(np.mean(x ** 2)), 1e-9) /
                        max(np.sqrt(np.mean(diff ** 2)), 1e-12))
    pcm = np.clip(y * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    digest = hashlib.sha256(open(dst, "rb").read()).hexdigest()
    key_path = key or dst + ".wmkey"
    doc = {"version": 1, "mode": "reference-fragile",
           "seed": seed, "strength": strength, "bits": bits, "sr": sr,
           "band_hz": [LOW_HZ, min(HIGH_HZ, sr / 2 - 1)],
           "energy": [round(v, 8) for v in before],
           "watermarked_sha256": digest}
    with open(key_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, separators=(",", ":"))
    return {"ok": True, "operation": "embed", "file": os.path.abspath(dst),
            "key": os.path.abspath(key_path), "seed": seed,
            "strength": strength, "bits": bits, "sr": sr,
            "snr_db": round(float(snr), 2), "sha256": digest}


def detect(ffmpeg, path, key=None, threshold=0.5):
    key_path = key or path + ".wmkey"
    if not os.path.isfile(key_path):
        return {"ok": False, "error": "MISSING_KEY", "key": os.path.abspath(key_path),
                "hint": "a reference-based watermark needs the .wmkey sidecar"}
    doc = json.load(open(key_path, encoding="utf-8"))
    if doc.get("version") != 1 or doc.get("mode") != "reference-fragile":
        return {"ok": False, "error": "UNSUPPORTED_KEY"}
    sig, sr = IA.decode(ffmpeg, path, 48000)
    x = np.asarray(sig, dtype=np.float64)
    if len(x) < FRAME * 2:
        return {"ok": False, "error": "TOO_SHORT"}
    groups = _bands(doc["sr"], doc["bits"])
    seq = _sequence(doc["seed"], doc["bits"])
    energy = np.asarray(_energy(_stft(x), groups))
    baseline = np.asarray(doc["energy"])
    ratio = energy / np.maximum(baseline, 1e-12)
    # Writing/decoding applies an unknown global gain; remove it so only the
    # relative sub-band pattern (the actual watermark) is compared.
    ratio = ratio / max(float(np.mean(ratio)), 1e-12)
    rel = ratio - 1.0
    score = float(np.mean(np.sign(rel) * seq))
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    return {"ok": True, "operation": "detect", "detected": bool(score >= threshold),
            "score": round(score, 4), "threshold": threshold,
            "seed": doc["seed"], "bits": doc["bits"],
            "sha256_matches_key": digest == doc.get("watermarked_sha256"),
            "confidence": "high" if score >= 0.8 else "medium" if score >= threshold else "none",
            "note": "fragile: any re-encode, trim or heavy processing invalidates it"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("embed")
    e.add_argument("src")
    e.add_argument("dst")
    e.add_argument("--key", help="sidecar path (default: <dst>.wmkey)")
    e.add_argument("--seed", type=int, default=DEFAULT_SEED)
    e.add_argument("--strength", type=float, default=DEFAULT_STRENGTH)
    e.add_argument("--bits", type=int, default=DEFAULT_BITS)
    e.add_argument("--ffmpeg", default="ffmpeg")
    d = sub.add_parser("detect")
    d.add_argument("path")
    d.add_argument("--key", help="sidecar path (default: <path>.wmkey)")
    d.add_argument("--threshold", type=float, default=0.5)
    d.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "embed":
        rep = embed(a.ffmpeg, a.src, a.dst, a.key, a.seed, a.strength, a.bits)
    else:
        rep = detect(a.ffmpeg, a.path, a.key, a.threshold)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
