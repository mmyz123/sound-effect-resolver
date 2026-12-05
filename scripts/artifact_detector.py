#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hunt encoding and rendering artefacts that ordinary QC flags miss.

Clipping and DC are easy; this also looks for a truncated high end (lossy
ceiling), spectral holes (a cancelled band), suspiciously few amplitude
levels (over-quantisation) and phase cancellation between stereo channels.
Every finding carries the measurement that triggered it.

  python scripts/artifact_detector.py scan a.wav
  python scripts/artifact_detector.py scan --dir specs_output --out findings.json

ffmpeg + numpy + stdlib only.
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import inspect_audio as IA  # noqa: E402
import accessibility as AC  # noqa: E402


def _stereo(ffmpeg, path, sr=48000):
    cmd = [ffmpeg, "-v", "error", "-i", path, "-ac", "2", "-ar", str(sr),
           "-f", "f32le", "-"]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 8:
        return None, None
    a = np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).reshape(-1, 2)
    return a[:, 0], a[:, 1]


def scan(ffmpeg, path):
    sig, sr = IA.decode(ffmpeg, path, 48000)
    x = np.asarray(sig, dtype=np.float64)
    findings = []
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak >= 0.999:
        findings.append({"type": "CLIPPING", "evidence": round(peak, 5),
                         "advice": "lower gain or true-peak limit before delivery"})
    dc = float(np.mean(x))
    if abs(dc) > 0.005:
        findings.append({"type": "DC_OFFSET", "evidence": round(dc, 5),
                         "advice": "apply a high-pass at 20 Hz"})
    bands = AC._band_energy(x, sr, normalize=True)
    edges = np.asarray(AC.EDGES[:-1])
    air = edges >= 12000
    air_share = float(np.sum(bands[air]))
    if air_share < 0.0005:
        findings.append({"type": "HF_TRUNCATED", "evidence": round(air_share, 7),
                         "advice": "lossy ceiling or hard low-pass; check the source encode"})
    med = float(np.median(bands[bands > 0]))
    holes = [i for i, v in enumerate(bands) if v < med * 0.02]
    if holes:
        findings.append({"type": "SPECTRAL_HOLE",
                         "evidence": ["%d-%d" % (AC.EDGES[i], AC.EDGES[i + 1])
                                      for i in holes[:5]],
                         "advice": "phase cancellation or a notch filter; inspect the chain"})
    q = np.round(x * 32767.0).astype(np.int32)
    span = int(q.max() - q.min()) if len(q) else 0
    levels = len(np.unique(q[:min(len(q), 200000)]))
    if span > 500 and levels < max(8, span // 40):
        findings.append({"type": "OVER_QUANTISED", "evidence": levels,
                         "advice": "very few amplitude levels for the dynamic range; check bit depth"})
    left, right = _stereo(ffmpeg, path)
    if left is not None and len(left) > 100:
        l, r = left - left.mean(), right - right.mean()
        corr = float(np.dot(l, r) /
                     max(1e-12, np.linalg.norm(l) * np.linalg.norm(r)))
        if corr < 0.0:
            findings.append({"type": "PHASE_CANCELLATION", "evidence": round(corr, 4),
                             "advice": "channels are anti-correlated; mono fold-down will collapse"})
        lr = float(np.sqrt(np.mean(left ** 2)))
        rr = float(np.sqrt(np.mean(right ** 2)))
        if min(lr, rr) < 1e-5 and max(lr, rr) > 1e-3:
            findings.append({"type": "DEAD_CHANNEL", "evidence": [round(lr, 6), round(rr, 6)],
                             "advice": "one channel is silent"})
    return {"ok": True, "file": os.path.abspath(path), "findings": findings,
            "finding_count": len(findings),
            "verdict": "CLEAN" if not findings else "ARTEFACTS",
            "note": "heuristic signal inspection; confirm by listening"}


def scan_dir(ffmpeg, directory, limit=40):
    files = []
    for root, _d, names in os.walk(directory):
        for fn in sorted(names):
            if fn.lower().endswith((".wav", ".ogg", ".mp3", ".flac", ".m4a")):
                files.append(os.path.join(root, fn))
    rows = [scan(ffmpeg, p) for p in files[:limit]]
    dirty = [r for r in rows if r["finding_count"] > 0]
    types = sorted({f["type"] for r in dirty for f in r["findings"]})
    return {"ok": True, "scanned": len(rows), "affected": len(dirty),
            "artefact_types": types,
            "worst": [{"file": r["file"], "types": [f["type"] for f in r["findings"]]}
                      for r in dirty[:10]], "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("scan", help="scan one file or a directory")
    p.add_argument("path", nargs="?")
    p.add_argument("--dir")
    p.add_argument("--limit", type=int, default=40)
    p.add_argument("--out")
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.dir:
        out = scan_dir(a.ffmpeg, a.dir, a.limit)
    elif a.path:
        out = scan(a.ffmpeg, a.path)
    else:
        ap.print_help()
        return 0
    if a.out and out.get("ok"):
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
