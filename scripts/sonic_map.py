#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Perceptual map of a sound library: where it is crowded and where it is empty.

Duplicate detection asks "are two of these the same?". This asks the opposite:
"which regions of sound design space have nothing in them?". Each clip becomes
an 8-dimension descriptor (brightness, noisiness, zero-crossing, duration,
attack, low/mid/high balance); PCA projects it to 2D and a occupancy grid
exposes crowded cells and empty cells. Empty cells are converted back into
plain-language target descriptors so they can be handed straight to synthesis.

  python scripts/sonic_map.py map --dir library/sounds --grid 12
  python scripts/sonic_map.py gaps --library library/index.json --top 8
  python scripts/sonic_map.py map --dir library/sounds --svg map.svg

numpy + ffmpeg + stdlib only.
"""

import argparse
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

DIMS = ["log_centroid", "flatness", "log_zcr", "log_duration_ms",
        "attack_100ms", "low_frac", "mid_frac", "high_frac"]
AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a")


def _fast_features(ffmpeg, path):
    sig, sr = IA.decode(ffmpeg, path, 48000)
    x = np.asarray(sig, dtype=np.float64)
    if len(x) < 512:
        x = np.pad(x, (0, 512 - len(x)))
    n = len(x)
    peak_i = int(np.argmax(np.abs(x)))
    size = min(4096, n)
    start = max(0, min(n - size, peak_i - size // 2))
    seg = x[start:start + size]
    if len(seg) < size:
        seg = np.pad(seg, (0, size - len(seg)))
    spec = np.abs(np.fft.rfft(seg * np.hanning(size)))
    freqs = np.fft.rfftfreq(size, 1.0 / float(sr))
    total = float(np.sum(spec)) or 1.0
    centroid = float(np.sum(spec * freqs) / total)
    flatness = float(np.exp(np.mean(np.log(spec + 1e-12))) /
                     (np.mean(spec) + 1e-12))
    zcr = float(np.mean(np.abs(np.diff(np.sign(x))) > 0))
    frame = max(1, int(sr * 0.01))
    env = [math.sqrt(float(np.mean(x[i:i + frame] ** 2)))
           for i in range(0, n, frame)]
    pk = env.index(max(env)) * frame / float(sr) * 1000.0 if env else 0.0
    bands = AC._band_energy(x, sr, normalize=True)
    low = float(np.sum(bands[:6]))
    mid = float(np.sum(bands[6:14]))
    high = float(np.sum(bands[14:]))
    return [math.log10(centroid + 1.0), min(1.0, flatness),
            math.log10(zcr + 1e-4), math.log10(n / float(sr) * 1000.0),
            pk / 100.0, low, mid, high]


def _collect(paths, ffmpeg):
    if not paths:
        return [], []
    feats, good = [], []
    for p in paths:
        try:
            feats.append(_fast_features(ffmpeg, p))
            good.append(p)
        except Exception:
            continue
    return good, feats


def _words(vec):
    """Plain-language description of a descriptor vector (standardised dims)."""
    c, flat, zcr, dur, atk, low, mid, high = vec
    out = []
    # Values arrive standardised; compare against 0 (the pack mean).
    if c < -0.5:
        out.append("dark / low-centroid")
    elif c > 0.5:
        out.append("bright / high-centroid")
    else:
        out.append("neutral brightness")
    out.append("noisy" if flat > 0.3 else "tonal")
    out.append("long" if dur > 0.6 else "short")
    if low > 0.6:
        out.append("low-heavy")
    if high > 0.6:
        out.append("air-rich")
    if atk > 0.7:
        out.append("slow attack")
    return out


def build(ffmpeg, paths, grid=12, top=8, library=None):
    """Project a clip set into 2D and find crowded / empty grid cells."""
    good, feats = _collect(paths, ffmpeg)
    if len(feats) < 3:
        return {"ok": False, "error": "need at least 3 readable clips",
                "readable": len(feats)}
    X = np.asarray(feats, dtype=np.float64)
    mean = X.mean(axis=0)
    std = X.std(axis=0)
    std[std < 1e-9] = 1.0
    Z = (X - mean) / std
    U, S, Vt = np.linalg.svd(Z, full_matrices=False)
    pc = U[:, :2] * S[:2]
    lo, hi = pc.min(axis=0), pc.max(axis=0)
    span = np.maximum(hi - lo, 1e-9)
    cells = np.floor((pc - lo) / span * (grid - 1) + 0.5).astype(int)
    cells = np.clip(cells, 0, grid - 1)

    occupancy = {}
    for i, (cx, cy) in enumerate(cells):
        occupancy.setdefault((int(cx), int(cy)), []).append(i)
    occupied = set(occupancy)
    all_cells = {(x, y) for x in range(grid) for y in range(grid)}
    empties = all_cells - occupied
    if empties:
        centres = np.array([[lo[k] + (cell[k] / float(grid - 1)) * span[k]
                             for k in range(2)] for cell in sorted(empties)])
        dist = np.min(np.linalg.norm(
            centres[:, None, :] - pc[None, :, :], axis=2), axis=1)
        order = np.argsort(-dist)[:top]
        gaps = []
        for idx in order:
            cell = sorted(empties)[idx]
            target_pc = centres[idx]
            # Approximate the original standardised descriptor at this point.
            vec = mean + std * (target_pc @ Vt[:2])
            gaps.append({"cell": list(cell), "distance_to_nearest_clip":
                         round(float(dist[idx]), 3),
                         "target_descriptor": [round(float(v), 3) for v in vec],
                         "description": _words(vec)})
    else:
        gaps = []
    crowded = sorted(occupancy.items(), key=lambda kv: -len(kv[1]))[:top]
    rows = [{"file": good[i], "cell": cells[i].tolist(),
             "pc": [round(float(pc[i, 0]), 3), round(float(pc[i, 1]), 3)]}
            for i in range(len(good))]
    return {"ok": True, "clips": len(good), "grid": grid,
            "dimensions": DIMS,
            "explained_variance": [round(float(v), 4)
                                   for v in (S ** 2 / max(1e-12, np.sum(S ** 2)))[:2]],
            "occupied_cells": len(occupied), "empty_cells": len(empties),
            "sparsity": round(len(empties) / float(grid * grid), 3),
            "crowded": [{"cell": list(k), "count": len(v),
                         "files": [good[i] for i in v[:4]]}
                        for k, v in crowded],
            "gaps": gaps, "rows": rows,
            "note": "PCA on fast descriptors; gaps are design suggestions, not proof"}


def write_svg(report, dst):
    if isinstance(report, str):
        with open(report, encoding="utf-8") as fh:
            report = json.load(fh)
    g = report.get("grid", 12)
    W = H = 720
    pad = 36
    step = (W - 2 * pad) / float(g)
    counts = {}
    for r in report.get("rows", []):
        k = tuple(r.get("cell", [0, 0]))
        counts[k] = counts.get(k, 0) + 1
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (W, H, W, H),
             '<rect width="100%" height="100%" fill="#10131a"/>',
             '<text x="%d" y="22" fill="#cfd6e4" font-size="14">Sonic map — %d clips, %.0f%% empty cells</text>' %
             (pad, report.get("clips", 0), 100.0 * report.get("sparsity", 0))]
    for gap in report.get("gaps", [])[:8]:
        x, y = gap["cell"]
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="none" stroke="#e0a24a" stroke-dasharray="3 2" opacity="0.8"/>' %
                     (pad + x * step, H - pad - (y + 1) * step, step, step))
    for (x, y), n in sorted(counts.items()):
        cx = pad + (x + 0.5) * step
        cy = H - pad - (y + 0.5) * step
        rad = min(11.0, 3.0 + 2.2 * n)
        parts.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="#4fc3f7" opacity="0.55"/>' %
                     (cx, cy, rad))
    parts.append('<text x="%d" y="%d" fill="#8a94a6" font-size="11">PC1 →</text>' %
                 (pad, H - 12))
    parts.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return {"ok": True, "file": os.path.abspath(dst),
            "points": sum(counts.values()), "gaps_marked": len(report.get("gaps", []))}


def _files_from_args(args):
    out = []
    if args.dir:
        for root, _dirs, files in os.walk(args.dir):
            for fn in sorted(files):
                if fn.lower().endswith(AUDIO_EXT):
                    out.append(os.path.join(root, fn))
    if args.library:
        with open(args.library, encoding="utf-8") as fh:
            doc = json.load(fh)
        base = os.path.dirname(os.path.abspath(args.library))
        for s in doc.get("sounds", []):
            f = s.get("file")
            if not f:
                continue
            p = f if os.path.isabs(f) else os.path.join(base, f)
            if os.path.isfile(p):
                out.append(p)
    out.extend(args.files or [])
    return sorted(set(out))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--dir")
        p.add_argument("--library")
        p.add_argument("files", nargs="*")
        p.add_argument("--grid", type=int, default=12)
        p.add_argument("--top", type=int, default=8)
        p.add_argument("--ffmpeg", default="ffmpeg")

    p = sub.add_parser("map", help="build the perceptual map")
    common(p)
    p.add_argument("--svg")
    p.add_argument("--out")
    p = sub.add_parser("gaps", help="only report empty design regions")
    common(p)
    p = sub.add_parser("svg", help="render an existing report as SVG")
    p.add_argument("report")
    p.add_argument("--out", required=True)

    a = ap.parse_args(argv)
    if a.cmd == "svg":
        out = write_svg(a.report, a.out)
    else:
        rep = build(a.ffmpeg, _files_from_args(a), a.grid, a.top)
        if a.cmd == "gaps":
            out = {"ok": rep.get("ok"), "clips": rep.get("clips"),
                   "sparsity": rep.get("sparsity"),
                   "empty_cells": rep.get("empty_cells"),
                   "gaps": rep.get("gaps"), "error": rep.get("error")}
        else:
            out = rep
            if a.svg:
                out["svg"] = write_svg(rep, a.svg)
        if a.out and out.get("ok"):
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
