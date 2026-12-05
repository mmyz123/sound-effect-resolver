#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Find UI / game cues that are different files but sound too similar.

Duplicate detection catches the same audio re-ingested. This catches a
different problem: 'confirm' and 'cancel' are separate assets but players
cannot tell them apart. Each signature combines 24 Bark-band balance, the
amplitude envelope and duration; pairwise distance is reported in human terms
with a concrete suggestion for separating the pair.

  python scripts/discriminability.py files confirm.wav cancel.wav
  python scripts/discriminability.py pack --dir specs_output
  python scripts/discriminability.py matrix --dir specs_output --out matrix.csv

ffmpeg + numpy + stdlib only.
"""

import argparse
import csv
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import inspect_audio as IA  # noqa: E402
import accessibility as AC  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a")
CONFUSABLE = 0.25
MARGINAL = 0.45


def _signature(ffmpeg, path):
    sig, sr = IA.decode(ffmpeg, path, 48000)
    x = np.asarray(sig, dtype=np.float64)
    bands = AC._band_energy(x, sr, normalize=True)
    frame = max(1, int(sr * 0.01))
    env = np.array([math.sqrt(float(np.mean(x[i:i + frame] ** 2)))
                    for i in range(0, len(x), frame)])
    env = env[:160]
    s = float(np.sum(env))
    env = env / s if s > 1e-12 else env
    pk = int(np.argmax(env)) if len(env) else 0
    return {"file": path, "bands": bands, "envelope": env,
            "duration_ms": len(x) / float(sr) * 1000.0,
            "attack_ms": pk * 10.0}


def _cosine(a, b):
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    return float(np.dot(a, b) / (na * nb + 1e-12))


def distance(sa, sb):
    la, lb = np.log(sa["bands"] + 1e-6), np.log(sb["bands"] + 1e-6)
    la, lb = la - la.mean(), lb - lb.mean()
    spectral = max(0.0, 1.0 - _cosine(la, lb))
    n = min(len(sa["envelope"]), len(sb["envelope"]))
    temporal = max(0.0, 1.0 - _cosine(sa["envelope"][:n], sb["envelope"][:n]))
    ratio = max(1.0, sa["duration_ms"]) / max(1.0, sb["duration_ms"])
    duration = min(1.0, abs(math.log(ratio)) / math.log(4.0))
    combined = 0.55 * spectral + 0.30 * temporal + 0.15 * duration
    return {"spectral": round(spectral, 4), "temporal": round(temporal, 4),
            "duration": round(duration, 4),
            "distance": round(float(combined), 4)}


def _explain(sa, sb, d):
    verdict = "CONFUSABLE" if d["distance"] < CONFUSABLE else \
              "MARGINAL" if d["distance"] < MARGINAL else "DISTINCT"
    driver = max(("spectral", "temporal", "duration"), key=lambda k: d[k])
    advice = []
    if verdict != "DISTINCT":
        if driver == "spectral":
            advice.append("separate them by spectral balance: brighten one, darken the other")
        elif driver == "temporal":
            advice.append("separate them in time: give one a slower attack or longer tail")
        else:
            advice.append("separate them by duration: make one distinctly longer")
        advice.append("do not rely on this pair alone for opposite meanings")
    return {"verdict": verdict, "main_difference": driver, "advice": advice}


def files(ffmpeg, a, b):
    sa, sb = _signature(ffmpeg, a), _signature(ffmpeg, b)
    d = distance(sa, sb)
    out = {"ok": True, "a": os.path.abspath(a), "b": os.path.abspath(b),
           "components": d}
    out.update(_explain(sa, sb, d))
    return out


def pack(ffmpeg, paths, top=10):
    sigs = []
    for p in paths:
        try:
            sigs.append(_signature(ffmpeg, p))
        except Exception:
            continue
    if len(sigs) < 2:
        return {"ok": False, "error": "need at least two readable clips"}
    pairs = []
    for i in range(len(sigs)):
        for j in range(i + 1, len(sigs)):
            d = distance(sigs[i], sigs[j])
            row = {"a": sigs[i]["file"], "b": sigs[j]["file"], **d}
            row.update(_explain(sigs[i], sigs[j], d))
            pairs.append(row)
    confusable = sorted([p for p in pairs if p["verdict"] == "CONFUSABLE"],
                        key=lambda p: p["distance"])
    marginal = sorted([p for p in pairs if p["verdict"] == "MARGINAL"],
                      key=lambda p: p["distance"])
    return {"ok": True, "clips": len(sigs), "pairs": len(pairs),
            "confusable_count": len(confusable), "marginal_count": len(marginal),
            "confusable": confusable[:top], "marginal": marginal[:top],
            "thresholds": {"confusable_below": CONFUSABLE, "marginal_below": MARGINAL},
            "note": "perceptual proxy on Bark bands + envelope; confirm by listening"}


def matrix(ffmpeg, paths, dst):
    sigs = []
    for p in paths:
        try:
            sigs.append(_signature(ffmpeg, p))
        except Exception:
            continue
    n = len(sigs)
    M = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            M[i, j] = 0.0 if i == j else distance(sigs[i], sigs[j])["distance"]
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow([""] + [os.path.basename(s["file"]) for s in sigs])
        for i, s in enumerate(sigs):
            w.writerow([os.path.basename(s["file"])] +
                       [round(float(M[i, j]), 3) for j in range(n)])
    return {"ok": True, "file": os.path.abspath(dst), "clips": n,
            "min_offdiag": round(float(np.min(M + np.eye(n) * 99)), 4) if n > 1 else 0.0,
            "confusable_pairs": int(np.sum(np.triu(M < CONFUSABLE, 1)))}


def _collect(files, dirs):
    out = list(f for f in (files or []) if os.path.isfile(f))
    for d in dirs or []:
        for root, _sub, names in os.walk(d):
            for fn in sorted(names):
                if fn.lower().endswith(AUDIO_EXT):
                    out.append(os.path.join(root, fn))
    return sorted(set(out))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("files", help="compare two clips")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--ffmpeg", default="ffmpeg")
    for name in ("pack", "matrix"):
        p = sub.add_parser(name)
        p.add_argument("files", nargs="*")
        p.add_argument("--dir", action="append", dest="dirs")
        p.add_argument("--ffmpeg", default="ffmpeg")
        if name == "matrix":
            p.add_argument("--out", required=True)
        else:
            p.add_argument("--top", type=int, default=10)
    a = ap.parse_args(argv)
    if a.cmd == "files":
        out = files(a.ffmpeg, a.a, a.b)
    elif a.cmd == "pack":
        out = pack(a.ffmpeg, _collect(a.files, a.dirs), a.top)
    elif a.cmd == "matrix":
        out = matrix(a.ffmpeg, _collect(a.files, a.dirs), a.out)
    else:
        ap.print_help()
        return 0
    brief = dict(out)
    if "confusable" in brief:
        brief["confusable"] = brief["confusable"][:3]
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
