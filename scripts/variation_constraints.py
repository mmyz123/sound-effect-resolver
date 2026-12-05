#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Perceptual distance constraints on generated variations.

variation.py produces N deterministic variants but does not check whether they
are perceptually useful: two that sound identical waste a voice slot, two that
sound like different assets break identity. This measures pairwise acoustic
distance in Bark bands and flags TOO_CLOSE / OK / TOO_FAR against bounds.

  python scripts/variation_constraints.py check --dir variants --lower 0.08 --upper 0.55
  python scripts/variation_constraints.py check --dir variants --out report.json

ffmpeg + numpy. Deterministic.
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
EDGES = np.array([0, 100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270,
                  1480, 1720, 2000, 2320, 2700, 3150, 3700, 4400, 5300,
                  6400, 7700, 9500, 12000, 15500, 24000])


def signature(ffmpeg, path, sr=48000):
    if IA is not None:
        sig, rate = IA.decode(ffmpeg, path, sr)
    else:  # pragma: no cover
        import subprocess
        p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ar", str(sr),
                            "-ac", "1", "-f", "f32le", "-"], capture_output=True)
        sig = np.frombuffer(p.stdout, dtype="<f4").astype(float)
        rate = sr
    x = np.asarray(sig, float)
    if x.size == 0:
        return None
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1.0 / rate)
    bands = []
    for lo, hi in zip(EDGES[:-1], EDGES[1:]):
        sel = (freqs >= lo) & (freqs < hi)
        bands.append(spec[sel].sum())
    b = np.log(np.asarray(bands) + 1e-12)
    b = b - b.mean()
    env = np.abs(x)
    frame = max(1, rate // 100)
    e = env[:len(env) // frame * frame].reshape(-1, frame).mean(axis=1)
    e = e / (e.max() + 1e-12)
    return {"bands": b, "env": e}


def distance(a, b):
    ba, bb = np.asarray(a["bands"]), np.asarray(b["bands"])
    spectral = 1.0 - float(np.dot(ba, bb) /
                           (np.linalg.norm(ba) * np.linalg.norm(bb) + 1e-12))
    la, lb = len(a["env"]), len(b["env"])
    n = min(la, lb)
    env = float(np.mean(np.abs(a["env"][:n] - b["env"][:n]))) if n else 0.0
    return round(min(1.0, max(0.0, 0.75 * spectral + 0.25 * env)), 4)


def check(ffmpeg, paths, lower=0.08, upper=0.55):
    sigs = {}
    for p in paths:
        s = signature(ffmpeg, p)
        if s is not None:
            sigs[os.path.abspath(p)] = s
    names = sorted(sigs)
    rows = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            d = distance(sigs[names[i]], sigs[names[j]])
            verdict = "TOO_CLOSE" if d < lower else ("TOO_FAR" if d > upper else "OK")
            rows.append({"a": os.path.basename(names[i]),
                         "b": os.path.basename(names[j]),
                         "distance": d, "verdict": verdict})
    close = sum(1 for r in rows if r["verdict"] == "TOO_CLOSE")
    far = sum(1 for r in rows if r["verdict"] == "TOO_FAR")
    ok = len(rows) - close - far
    return {"ok": True, "files": len(names), "pairs": len(rows),
            "lower": lower, "upper": upper, "ok_pairs": ok,
            "too_close": close, "too_far": far,
            "verdict": "USEFUL" if close == 0 and far == 0 else "REVIEW",
            "rows": rows,
            "hint": ("raise pitch/seed spread between near-duplicate variants"
                     if close else "tighten variation parameters — identity lost"
                     if far else "")}


def _paths_from_dir(d):
    return [os.path.join(d, f) for f in sorted(os.listdir(d))
            if f.lower().endswith(AUDIO_EXT)]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("check")
    p.add_argument("--dir")
    p.add_argument("--files", nargs="*", default=[])
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--lower", type=float, default=0.08)
    p.add_argument("--upper", type=float, default=0.55)
    p.add_argument("--out")
    args = ap.parse_args(argv)
    paths = (list(args.files) +
             (_paths_from_dir(args.dir) if args.dir else []))
    if args.cmd != "check" or not paths:
        ap.print_help()
        return 2
    rep = check(args.ffmpeg, paths, args.lower, args.upper)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
