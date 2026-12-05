#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Phase-alignment and gain-compensation advice for stacked layers.

layer_stack sums layers with a shared bus but does not check whether the layers
arrive in phase; a misaligned transient loses low end and a polarity flip can
cancel entirely. This measures pairwise GCC-PHAT delay on the low bands,
detects inverted polarity, and returns per-layer delay/gain compensation that
can be applied by chain or ffmpeg adelay/volume before summing.

  python scripts/layer_alignment.py analyse --files a.wav b.wav c.wav --out advice.json
  python scripts/layer_alignment.py analyse --dir layers --reference a.wav

ffmpeg + numpy. Read-only (emits advice, never modifies files).
"""

import argparse
import json
import os
import sys

import numpy as np  # noqa: E402

try:
    import inspect_audio as IA  # noqa: E402
except ImportError:  # pragma: no cover
    IA = None

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a")
LOW_HZ = 1200


def decode(ffmpeg, path, sr=48000):
    if IA is not None:
        sig, rate = IA.decode(ffmpeg, path, sr)
    else:  # pragma: no cover
        import subprocess
        p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ar", str(sr),
                            "-ac", "1", "-f", "f32le", "-"], capture_output=True)
        sig, rate = np.frombuffer(p.stdout, dtype="<f4").astype(float), sr
    return np.asarray(sig, float), rate


def estimate_delay(ref, target, sr):
    n = min(len(ref), len(target))
    if n < 512:
        return 0, 0.0
    # Low-pass by simple averaging to focus on time structure, not timbre.
    lf = np.fft.rfft(ref[:n]); rf = np.fft.rfft(target[:n])
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    keep = freqs <= LOW_HZ
    cross = lf * np.conj(rf)
    cross[~keep] = 0
    cross /= np.maximum(np.abs(cross), 1e-12)
    cc = np.fft.irfft(cross, n)
    max_lag = int(sr * 0.05)
    lags = np.concatenate([np.arange(n - max_lag, n), np.arange(0, max_lag + 1)])
    lag = int(lags[int(np.argmax(cc[lags]))])
    if lag > n // 2:
        lag -= n
    corr = float(cc[lag % n])
    return lag, corr


def analyse(ffmpeg, paths, reference=None):
    sigs = {}
    rates = {}
    for p in paths:
        x, sr = decode(ffmpeg, p)
        sigs[os.path.abspath(p)] = x
        rates[os.path.abspath(p)] = sr
    names = sorted(sigs)
    if not names:
        return {"ok": False, "error": "NO_AUDIO"}
    ref = os.path.abspath(reference) if reference and os.path.isabs(reference) else None
    if ref is None and reference:
        cand = os.path.abspath(reference)
        ref = cand if cand in sigs else next((n for n in names
                                              if os.path.basename(n) == os.path.basename(reference)), names[0])
    ref = ref or names[0]
    rows = []
    for n in names:
        if n == ref:
            rows.append({"layer": os.path.basename(n), "reference": True,
                         "delay_ms": 0.0, "correlation": 1.0, "polarity": "same",
                         "gain_db": 0.0})
            continue
        lag, corr = estimate_delay(sigs[ref], sigs[n], rates[n])
        sr = rates[n]
        ms = round(lag / float(sr) * 1000.0, 3)
        polarity = "inverted" if corr < -0.4 else "same"
        # Positive lag = target arrives later => needs negative advance advice.
        rows.append({"layer": os.path.basename(n), "reference": False,
                     "delay_ms": ms, "correlation": round(corr, 3),
                     "polarity": polarity,
                     "gain_db": -3.0 if polarity == "inverted" else 0.0,
                     "ffmpeg_adelay": max(0, int(round(-ms)))})
    risky = [r for r in rows if r["polarity"] == "inverted" or
             abs(r["delay_ms"]) > 5.0]
    return {"ok": True, "reference": os.path.basename(ref), "layers": len(rows),
            "verdict": "ALIGN" if risky else "COHERENT",
            "risky_layers": [r["layer"] for r in risky], "rows": rows,
            "hint": ("apply per-layer adelay/volume before summing" if risky
                     else "layers are phase-coherent enough to sum directly")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("analyse")
    p.add_argument("--dir")
    p.add_argument("--files", nargs="*", default=[])
    p.add_argument("--reference")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--out")
    args = ap.parse_args(argv)
    paths = list(args.files)
    if args.dir:
        paths += [os.path.join(args.dir, f) for f in sorted(os.listdir(args.dir))
                  if f.lower().endswith(AUDIO_EXT)]
    if args.cmd != "analyse" or not paths:
        ap.print_help()
        return 2
    rep = analyse(args.ffmpeg, paths, args.reference)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
