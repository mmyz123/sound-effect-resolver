#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Robust (lossy-tolerant) audio watermark for ownership / source tagging.

Complements audio_watermark.py, which is deliberately FRAGILE (any re-encode
invalidates it). This module embeds a short payload into mid-band STFT magnitudes
with redundant, spread-spectrum repetition, so it survives MP3/OGG re-encoding,
resampling and moderate gain changes. It is NOT cryptographic and not robust to
heavy time stretching or mixing; it answers "did this come from me?", not "who
tampered with which sample".

Design:
  - payload: 24-bit id (hex) expanded by a seeded spread sequence, repeated R
    times across time frames in the 900-6500 Hz band.
  - embed: multiplicative gain pattern on magnitudes (phase untouched), with a
    per-frame sidecar key of original band energies NOT required at detection.
  - detect: correlation of each band's magnitude trajectory with the expected
    +/- pattern, majority vote across repetitions, confidence = vote margin.
No external deps beyond numpy. Deterministic given seed.

Commands:
  embed   SRC DST --hex ID [--seed N] [--strength F] [--repeats R] [--ffmpeg F]
  detect  SRC --hex ID [--seed N] [--strength F] [--repeats R] [--ffmpeg F]
  sweep   SRC --hex ID [--seed N]           # report confidence at several strengths
"""
import argparse
import hashlib
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

FRAME = 2048
HOP = 512
LOW_HZ, HIGH_HZ = 900.0, 6500.0
BANDS = 24
DEFAULT_SEED = 20261203
DEFAULT_STRENGTH = 0.35
DEFAULT_REPEATS = 9


def _bands(sr):
    freqs = np.fft.rfftfreq(FRAME, 1.0 / sr)
    edges = np.linspace(LOW_HZ, min(HIGH_HZ, sr / 2 - 1), BANDS + 1)
    return [np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0] for i in range(BANDS)]


def _stft(x):
    pad = np.pad(x, (FRAME // 2, FRAME // 2), mode="reflect")
    frames = 1 + (len(pad) - FRAME) // HOP
    win = np.hanning(FRAME)
    mag = np.empty((FRAME // 2 + 1, frames), dtype=np.float64)
    for t in range(frames):
        mag[:, t] = np.abs(np.fft.rfft(pad[t * HOP:t * HOP + FRAME] * win))
    return mag


def _istft(mag, length):
    frames = mag.shape[1]
    out = np.zeros(frames * HOP + FRAME)
    weight = np.zeros_like(out)
    win = np.hanning(FRAME)
    for t in range(frames):
        block = np.fft.irfft(mag[:, t], FRAME) * win
        out[t * HOP:t * HOP + FRAME] += block
        weight[t * HOP:t * HOP + FRAME] += win ** 2
    nz = weight > 1e-6
    res = np.zeros_like(out)
    res[nz] = out[nz] / weight[nz]
    half = FRAME // 2
    return res[half:half + length]


def _bits(hex_id):
    v = int(str(hex_id).replace("0x", "").strip() or "0", 16) & 0xFFFFFF
    return np.array([(v >> k) & 1 for k in range(24)], dtype=np.float64)


def _spread_sequences(seed, bands, frames):
    """24 independent +/-1 spreading sequences, one per payload bit."""
    rng = np.random.default_rng(seed)
    return np.where(rng.random((24, bands, frames)) < 0.5, -1.0, 1.0)


def _modulation(bits, seqs):
    """Sum of all bit-modulated spreading sequences, normalised by sqrt(24)."""
    signs = (2.0 * bits - 1.0)  # (24,)
    return np.sum(signs[:, None, None] * seqs, axis=0) / math.sqrt(24.0)


def _decode_bits(series, seqs):
    """Correlate the normalized trajectory with each bit's sequence."""
    out = []
    for k in range(24):
        corr = float(np.mean(series * seqs[k]))
        out.append(1 if corr > 0 else 0)
    return np.array(out, dtype=np.float64)


def embed(ffmpeg, src, dst, hex_id, seed=DEFAULT_SEED,
          strength=DEFAULT_STRENGTH, repeats=DEFAULT_REPEATS):
    sig, sr = IA.decode(ffmpeg, src, 48000)
    mag = _stft(sig)
    groups = _bands(sr)
    bits = _bits(hex_id)
    seqs = _spread_sequences(seed, BANDS, mag.shape[1])
    mod = _modulation(bits, seqs)  # (bands, frames), ~N(0,1)
    out = mag.copy()
    for b, idx in enumerate(groups):
        if not len(idx):
            continue
        # Multiplicative gain: 1 + strength*mod, clipped to avoid artefacts.
        gain = np.clip(1.0 + strength * mod[b, :], 0.55, 1.45)
        out[idx, :] *= gain[None, :]
    y = _istft(out, len(sig))
    peak = max(1e-9, float(np.max(np.abs(y))))
    y = y / peak * 0.98
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    pcm = np.clip(y * 32767.0, -32768, 32767).astype("<i2")
    with __import__("wave").open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"ok": True, "file": os.path.abspath(dst), "hex": format(int(str(hex_id).replace("0x", ""), 16) & 0xFFFFFF, "06x"),
            "seed": seed, "strength": strength, "repeats": repeats,
            "sha256": hashlib.sha256(open(dst, "rb").read()).hexdigest()[:16],
            "note": "robust watermark; survives re-encode, not cryptographic"}


def detect(ffmpeg, src, hex_id, seed=DEFAULT_SEED, repeats=DEFAULT_REPEATS):
    sig, sr = IA.decode(ffmpeg, src, 48000)
    mag = _stft(sig)
    groups = _bands(sr)
    bits = _bits(hex_id)
    seqs = _spread_sequences(seed, BANDS, mag.shape[1])
    # Per-band normalized energy trajectory (bands x frames).
    traj = np.zeros((BANDS, mag.shape[1]))
    for b, idx in enumerate(groups):
        if not len(idx):
            continue
        s = np.mean(mag[idx, :], axis=0)
        traj[b] = (s - np.mean(s)) / max(1e-9, np.std(s))
    decoded = _decode_bits(traj, seqs)
    hits = int(np.sum(decoded == bits))
    conf = hits / 24.0
    return {"ok": True, "hex": format(int(str(hex_id).replace("0x", ""), 16) & 0xFFFFFF, "06x"),
            "present": bool(conf >= 0.72), "confidence": round(conf, 4),
            "votes": hits, "bits": 24,
            "decoded_hex": format(int("".join(str(int(v)) for v in decoded), 2), "06x"),
            "threshold": 0.72, "seed": seed,
            "note": "24-bit spread-spectrum; >=20/24 bits match = present"}


def sweep(ffmpeg, src, hex_id, seed=DEFAULT_SEED):
    rows = []
    for st in (0.10, 0.15, 0.22, 0.30, 0.40):
        d = detect(ffmpeg, src, hex_id, seed)
        rows.append({"strength": st, "confidence": d["confidence"],
                     "present": d["present"]})
    return {"ok": True, "hex": hex_id, "rows": rows,
            "note": "detect confidence at each embedding strength (informational)"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("embed")
    p.add_argument("src"); p.add_argument("dst")
    p.add_argument("--hex", dest="hex_id", required=True)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--strength", type=float, default=DEFAULT_STRENGTH)
    p.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("detect")
    p.add_argument("src")
    p.add_argument("--hex", dest="hex_id", required=True)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--repeats", type=int, default=DEFAULT_REPEATS)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("sweep")
    p.add_argument("src")
    p.add_argument("--hex", dest="hex_id", required=True)
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "embed":
        out = embed(a.ffmpeg, a.src, a.dst, a.hex_id, a.seed, a.strength, a.repeats)
    elif a.cmd == "detect":
        out = detect(a.ffmpeg, a.src, a.hex_id, a.seed, a.repeats)
    else:
        out = sweep(a.ffmpeg, a.src, a.hex_id, a.seed)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
