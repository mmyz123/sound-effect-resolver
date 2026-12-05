#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One health score for a sound pack across five independent dimensions.

There are many individual QA tools; this collapses them into a single
sortable number so a pack can be compared across releases. Five axes:
integrity (no flags), loudness consistency, perceptual variety, accessibility
and byte efficiency. Each is 0-100 and the radar shows where a pack is weak.

  python scripts/scorecard.py score --dir specs_output --limit 10
  python scripts/scorecard.py score --dir delivery --radar pack.svg --out score.json

ffmpeg + numpy + stdlib only.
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

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a")
WEIGHTS = {"integrity": 0.25, "loudness": 0.20, "variety": 0.20,
           "accessibility": 0.20, "efficiency": 0.15}


def _collect(dirs, files, limit):
    out = list(f for f in (files or []) if os.path.isfile(f))
    for d in dirs or []:
        for root, _sub, names in os.walk(d):
            for fn in sorted(names):
                if fn.lower().endswith(AUDIO_EXT):
                    out.append(os.path.join(root, fn))
    return sorted(set(out))[:limit]


def _score(ffmpeg, paths):
    feats, flags, lufs, sizes, bands = [], 0, [], [], []
    for p in paths:
        try:
            f = IA.analyze(p, ffmpeg)
            flags += 1 if f.get("flags") else 0
            if f.get("lufs") is not None:
                lufs.append(float(f["lufs"]))
            sizes.append(os.path.getsize(p))
            sig, sr = IA.decode(ffmpeg, p, 48000)
            bands.append(AC._band_energy(sig, sr, normalize=True))
        except Exception:
            continue
    n = max(1, len(bands))
    integrity = round(100.0 * (1.0 - flags / n), 1)
    spread = float(np.std(lufs)) if len(lufs) > 1 else 0.0
    loudness = round(max(0.0, 100.0 - spread * 12.0), 1)
    ds, count = 0.0, 0
    for i in range(len(bands)):
        for j in range(i + 1, len(bands)):
            la, lb = np.log(bands[i] + 1e-6), np.log(bands[j] + 1e-6)
            la, lb = la - la.mean(), lb - lb.mean()
            ds += 1.0 - float(np.dot(la, lb) /
                              (np.linalg.norm(la) * np.linalg.norm(lb) + 1e-12))
            count += 1
    mean_d = ds / max(1, count)
    variety = round(max(0.0, min(100.0, 100.0 * (1.0 - abs(mean_d - 0.35) / 0.35))), 1)
    keep = []
    for p in paths:
        try:
            sig, sr = IA.decode(ffmpeg, p, 48000)
            base = AC._band_energy(sig, sr, normalize=False)
            heard = AC._band_energy(AC._attenuated(sig, sr, "presbycusis_mild"),
                                    sr, normalize=False)
            edges = np.asarray(AC.EDGES[:-1])
            sel = edges >= 2000
            keep.append(float(np.clip(np.sum(heard[sel]) /
                                      max(1e-9, np.sum(base[sel])), 0.0, 1.0)))
        except Exception:
            continue
    accessibility = round(100.0 * float(np.mean(keep)), 1) if keep else 0.0
    avg_kb = float(np.mean(sizes)) / 1024.0 if sizes else 0.0
    efficiency = round(max(0.0, 100.0 - avg_kb * 0.3), 1)
    axes = {"integrity": integrity, "loudness": loudness, "variety": variety,
            "accessibility": accessibility, "efficiency": efficiency}
    total = round(sum(axes[k] * WEIGHTS[k] for k in axes), 1)
    grade = "A" if total >= 85 else "B" if total >= 70 else \
            "C" if total >= 55 else "D"
    weakest = min(axes, key=axes.get)
    return {"ok": True, "clips": n, "axes": axes, "weights": WEIGHTS,
            "score": total, "grade": grade, "weakest_axis": weakest,
            "stats": {"flagged_clips": flags, "lufs_spread_db": round(spread, 2),
                      "mean_pair_distance": round(mean_d, 3),
                      "avg_size_kb": round(avg_kb, 1)},
            "note": "heuristic composite; not a listening test"}


def radar(report, dst):
    if isinstance(report, str):
        with open(report, encoding="utf-8") as fh:
            report = json.load(fh)
    axes = report.get("axes", {})
    names = list(axes)
    cx, cy, rmax = 360, 300, 190
    n = len(names)
    pts = []
    for i, name in enumerate(names):
        ang = -math.pi / 2 + 2 * math.pi * i / n
        rr = rmax * max(0.0, min(100.0, axes[name])) / 100.0
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="720" height="620" viewBox="0 0 720 620">',
             '<rect width="100%" height="100%" fill="#10131a"/>',
             '<text x="40" y="38" fill="#cfd6e4" font-size="18">Pack score %s (%s) — %d clips</text>' %
             (report.get("score"), report.get("grade"), report.get("clips", 0))]
    for ring in (25, 50, 75, 100):
        poly = " ".join("%.1f,%.1f" % (cx + rmax * ring / 100.0 * math.cos(-math.pi / 2 + 2 * math.pi * i / n),
                                       cy + rmax * ring / 100.0 * math.sin(-math.pi / 2 + 2 * math.pi * i / n))
                        for i in range(n))
        parts.append('<polygon points="%s" fill="none" stroke="#30384a" stroke-width="1"/>' % poly)
    for i, name in enumerate(names):
        ang = -math.pi / 2 + 2 * math.pi * i / n
        lx, ly = cx + (rmax + 32) * math.cos(ang), cy + (rmax + 32) * math.sin(ang)
        parts.append('<line x1="%d" y1="%d" x2="%.1f" y2="%.1f" stroke="#30384a"/>' %
                     (cx, cy, cx + rmax * math.cos(ang), cy + rmax * math.sin(ang)))
        parts.append('<text x="%.1f" y="%.1f" fill="#9aa5b8" font-size="13" text-anchor="middle">%s %s</text>' %
                     (lx, ly, name, axes[name]))
    parts.append('<polygon points="%s" fill="#4fc3f7" fill-opacity="0.28" stroke="#4fc3f7" stroke-width="2"/>' %
                 " ".join("%.1f,%.1f" % p for p in pts))
    parts.append('</svg>')
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write("\n".join(parts))
    return {"ok": True, "file": os.path.abspath(dst), "axes": len(names)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("score", help="score a pack")
    p.add_argument("--dir", action="append", dest="dirs")
    p.add_argument("files", nargs="*")
    p.add_argument("--limit", type=int, default=12)
    p.add_argument("--radar")
    p.add_argument("--out")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("radar", help="render SVG from an existing score")
    p.add_argument("report")
    p.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "score":
        out = _score(a.ffmpeg, _collect(a.dirs, a.files, a.limit))
        if a.radar and out.get("ok"):
            out["radar_file"] = radar(out, a.radar)["file"]
        if a.out and out.get("ok"):
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    elif a.cmd == "radar":
        out = radar(a.report, a.out)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
