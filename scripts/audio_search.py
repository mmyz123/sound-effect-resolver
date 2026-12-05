#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Query the library by a *sound* instead of a text intent.

Extracts a compact, gain-invariant acoustic fingerprint (log-band spectrum,
brightness, flatness, crest, zero crossings, attack/decay shape) and ranks
files by weighted cosine distance. Explains *why* two sounds match, so an agent
can audit the result instead of trusting a score.

  python scripts/audio_search.py query ref.wav --library --limit 5
  python scripts/audio_search.py query ref.wav --dir ./new_pack --explain
  python scripts/audio_search.py query ref.wav --bank --limit 5
"""

import argparse
import json
import math
import os
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inspect_audio as IA  # noqa: E402
import library as L  # noqa: E402
import procedural_bank as PB  # noqa: E402

SR = 22050
BANDS = 16
EDGES = np.logspace(math.log10(70), math.log10(10000), BANDS + 1)


def features(ffmpeg, path, sr=SR):
    """Return an 22-dim fingerprint; level-invariant, length-tolerant."""
    sig = np.asarray(IA.decode(ffmpeg, path, sr)[0], dtype=np.float64)
    n = len(sig)
    if n < 256:
        raise ValueError("audio too short to fingerprint: %s" % path)
    size = 1 << min(14, (n - 1).bit_length())
    block = sig[:size]
    window = np.hanning(len(block))
    mag = np.abs(np.fft.rfft(block * window))
    freq = np.fft.rfftfreq(len(block), 1.0 / sr)
    power = mag ** 2
    band = np.zeros(BANDS)
    for i in range(BANDS):
        m = (freq >= EDGES[i]) & (freq < EDGES[i + 1])
        band[i] = float(np.sum(power[m]))
    total = float(np.sum(band))
    band = band / total if total > 1e-12 else np.full(BANDS, 1.0 / BANDS)

    rms = float(np.sqrt(np.mean(sig ** 2)))
    peak = float(np.max(np.abs(sig)))
    crest = peak / max(rms, 1e-9)
    flat = float(np.exp(np.mean(np.log(mag + 1e-12))) /
                 max(np.mean(mag), 1e-12))
    centroid = float(np.sum(freq * power) / max(np.sum(power), 1e-12))
    zcr = float(np.mean((sig[1:] < 0) != (sig[:-1] < 0)))

    frame = max(64, int(sr * 0.02))
    env = np.array([math.sqrt(float(np.mean(sig[i:i + frame] ** 2)) + 1e-12)
                    for i in range(0, n, frame)])
    pk = int(np.argmax(env))
    attack = pk / max(len(env) - 1, 1)
    decay = 1.0 - attack
    # compress unbounded measures into comparable 0..1 ranges
    return np.concatenate([
        band * 4.0,
        [min(1.0, math.log10(centroid / 100.0) / 2.2),
         min(1.0, flat * 2.0),
         min(1.0, math.log10(crest + 1) / 1.5),
         min(1.0, zcr * 3.0), attack, decay,
         min(1.0, math.log10(1 + n / sr) / 1.5),
        ]])


WEIGHTS = np.array([1.0] * BANDS + [1.4, 1.1, 0.9, 0.8, 0.8, 0.4, 0.2])


def similarity(a, b, weights=WEIGHTS):
    w = weights if weights is not None else np.ones_like(a)
    na = float(np.linalg.norm(a * w))
    nb = float(np.linalg.norm(b * w))
    return float(np.dot(a * w, b * w) / (na * nb)) if na > 1e-9 and nb > 1e-9 else 0.0


def explain(a, b):
    """Human-readable reasons derived from the same fingerprint dimensions."""
    reasons = []
    band_diff = float(np.mean(np.abs(a[:BANDS] - b[:BANDS])))
    bright = a[BANDS] - b[BANDS]
    flat_diff = abs(a[BANDS + 1] - b[BANDS + 1])
    crest_diff = abs(a[BANDS + 2] - b[BANDS + 2])
    if band_diff < 0.06:
        reasons.append("频谱分布接近")
    if abs(bright) < 0.08:
        reasons.append("亮度接近")
    elif bright > 0:
        reasons.append("候选比参考更暗")
    else:
        reasons.append("候选更明亮")
    if flat_diff < 0.1:
        reasons.append("噪声/音调质感相似")
    if crest_diff < 0.1:
        reasons.append("瞬态冲击形态接近")
    if abs(a[BANDS + 4] - b[BANDS + 4]) < 0.12:
        reasons.append("起音位置接近")
    return reasons or ["整体声学轮廓相似"]


def collect_targets(args):
    targets = []
    if args.dir:
        for d in args.dir:
            for root, _dirs, files in os.walk(d):
                for f in files:
                    if f.lower().endswith((".wav", ".ogg", ".mp3", ".flac")):
                        targets.append((f, os.path.join(root, f)))
    if args.library:
        lib = L.load_library(args.library)
        base = os.path.dirname(os.path.abspath(args.library))
        for e in lib.get("sounds", []):
            p = os.path.join(base, e.get("file", ""))
            if os.path.exists(p):
                targets.append((e.get("id", e.get("file")), p))
    if args.bank:
        tmp = tempfile.mkdtemp(prefix="sfx_audio_search_")
        bank = PB.load_bank()
        for e in bank.get("entries", []):
            p = os.path.join(tmp, e["id"] + ".wav")
            try:
                PB.render_wav(e, p)
                targets.append(("bank:" + e["id"], p))
            except Exception:  # noqa: BLE001
                pass
    return targets


def search(ffmpeg, reference, targets, limit=10, with_explain=True):
    ref = features(ffmpeg, reference)
    rows = []
    for label, path in targets:
        try:
            f = features(ffmpeg, path)
            rows.append({"label": label, "file": os.path.abspath(path),
                         "score": round(similarity(ref, f), 4)})
            if with_explain:
                rows[-1]["why"] = explain(ref, f)
        except Exception as e:  # noqa: BLE001
            rows.append({"label": label, "file": path, "error": str(e)})
    rows = [r for r in rows if "score" in r]
    rows.sort(key=lambda r: r["score"], reverse=True)
    return {"reference": os.path.abspath(reference), "scanned": len(targets),
            "count": min(limit, len(rows)), "results": rows[:limit]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["query"])
    ap.add_argument("reference")
    ap.add_argument("--dir", action="append", default=[])
    ap.add_argument("--library")
    ap.add_argument("--bank", action="store_true")
    ap.add_argument("--limit", type=int, default=10)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--no-explain", action="store_true")
    a = ap.parse_args(argv)
    targets = collect_targets(a)
    if not targets:
        ap.error("no search targets: use --dir, --library or --bank")
    print(json.dumps(search(a.ffmpeg, a.reference, targets, a.limit,
                            not a.no_explain), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
