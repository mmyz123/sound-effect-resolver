#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Perceptual audio fingerprints for duplicate / near-duplicate detection.

A simplified landmark hash (Shazam-style): local spectral peaks in each frame
are paired with peaks a few frames later; the (f1, f2, dt) triples form a set.
Because peaks are picked relative to each frame's own maximum, the hash is
gain-invariant. This catches the real library problem — the same clip re-ingested
under a new name, a trim, or a slightly EQ'd copy — without ML dependencies.

  python scripts/dedupe.py hash clip.wav
  python scripts/dedupe.py compare a.wav b.wav
  python scripts/dedupe.py scan --dir library/sounds --threshold 0.30
  python scripts/dedupe.py scan --library --json

ffmpeg + stdlib only.
"""

import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

SR = 11025
FRAME = 1024
HOP = 512
MAX_DT = 16
TOP_PEAKS = 4
PAIRS_PER_ANCHOR = 6


def fingerprint(path, ffmpeg="ffmpeg"):
    """Return {'hashes': set[int], 'duration_ms': float, 'frames': int}."""
    sig, sr = IA.decode(ffmpeg, path, SR)
    n = len(sig)
    if n < FRAME:
        sig += [0.0] * (FRAME - n)
        n = len(sig)
    frames = []
    for start in range(0, n - FRAME + 1, HOP):
        seg = sig[start:start + FRAME]
        win = [x * (0.5 - 0.5 * math.cos(2 * math.pi * i / (FRAME - 1)))
               for i, x in enumerate(seg)]
        spec = [abs(x) for x in IA._fft(win)[:FRAME // 2]]
        peak = max(spec) or 1e-12
        cands = []
        for i in range(2, len(spec) - 2):
            if (spec[i] >= spec[i - 1] and spec[i] > spec[i + 1] and
                    spec[i] >= peak * 0.12):
                cands.append((spec[i], i))
        cands.sort(reverse=True)
        chosen = []
        for mag, i in cands:
            if all(abs(i - j) >= 5 for _m, j in chosen):
                chosen.append((mag, i))
            if len(chosen) >= TOP_PEAKS:
                break
        frames.append(sorted(i for _m, i in chosen))

    hashes = set()
    for t, peaks in enumerate(frames):
        for f1 in peaks:
            added = 0
            for dt in range(1, min(MAX_DT, len(frames) - t - 1) + 1):
                for f2 in frames[t + dt]:
                    h = ((f1 // 8) << 16) | ((f2 // 8) << 8) | dt
                    hashes.add(h)
                    added += 1
                    if added >= PAIRS_PER_ANCHOR:
                        break
                if added >= PAIRS_PER_ANCHOR:
                    break
    return {"hashes": hashes, "duration_ms": round(n / float(sr) * 1000.0, 1),
            "frames": len(frames)}


def similarity(a, b):
    """Return Jaccard and containment similarity of two fingerprint sets."""
    ha, hb = a["hashes"], b["hashes"]
    if not ha or not hb:
        return {"jaccard": 0.0, "containment": 0.0, "shared": 0,
                "verdict": "NO_SIGNAL"}
    inter = len(ha & hb)
    jac = inter / float(len(ha | hb))
    cont = inter / float(min(len(ha), len(hb)))
    verdict = "DUPLICATE" if jac >= 0.80 or cont >= 0.92 else \
              "NEAR_DUPLICATE" if jac >= 0.28 or cont >= 0.52 else "DIFFERENT"
    return {"jaccard": round(jac, 4), "containment": round(cont, 4),
            "shared": inter, "verdict": verdict}


def cmd_hash(args):
    fp = fingerprint(args.file, args.ffmpeg)
    return {"file": args.file, "frames": fp["frames"],
            "hash_count": len(fp["hashes"]), "duration_ms": fp["duration_ms"]}


def cmd_compare(args):
    a = fingerprint(args.a, args.ffmpeg)
    b = fingerprint(args.b, args.ffmpeg)
    r = similarity(a, b)
    r.update({"a": args.a, "b": args.b,
              "a_hashes": len(a["hashes"]), "b_hashes": len(b["hashes"])})
    return r


def cmd_scan(args):
    files = []
    if args.library:
        sys.path.insert(0, HERE)
        import resolve as R
        lib = R.load_library(R.DEFAULT_LIBRARY) if hasattr(R, "load_library") else \
              json.load(open(R.DEFAULT_LIBRARY, encoding="utf-8"))
        root = os.path.dirname(R.DEFAULT_LIBRARY)
        files = [os.path.join(root, e["file"]) for e in lib.get("sounds", [])
                 if e.get("file")]
        files = [f for f in files if os.path.isfile(f)]
    else:
        for base in args.dir or []:
            if os.path.isfile(base):
                files.append(base)
            elif os.path.isdir(base):
                for dp, _dn, fn in os.walk(base):
                    for name in fn:
                        if name.lower().endswith((".wav", ".ogg", ".mp3", ".flac")):
                            files.append(os.path.join(dp, name))
                    if not args.recursive:
                        break
    files = sorted(set(os.path.abspath(f) for f in files))
    fps = {}
    errors = []
    for f in files:
        try:
            fps[f] = fingerprint(f, args.ffmpeg)
        except Exception as e:
            errors.append({"file": f, "error": str(e)})
    pairs = []
    keys = sorted(fps)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            r = similarity(fps[a], fps[b])
            if r["jaccard"] >= args.threshold or r["containment"] >= min(0.9, args.threshold + 0.35):
                pairs.append({"a": a, "b": b, **r})
    pairs.sort(key=lambda x: -x["jaccard"])
    return {"scanned": len(files), "fingerprinted": len(fps),
            "errors": errors, "threshold": args.threshold,
            "duplicate_groups": len(pairs), "pairs": pairs}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hash")
    h.add_argument("file")
    h.add_argument("--ffmpeg", default="ffmpeg")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--ffmpeg", default="ffmpeg")
    s = sub.add_parser("scan")
    s.add_argument("--dir", action="append", default=[])
    s.add_argument("--library", action="store_true")
    s.add_argument("--recursive", action="store_true")
    s.add_argument("--threshold", type=float, default=0.28)
    s.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "hash":
            out = cmd_hash(a)
        elif a.cmd == "compare":
            out = cmd_compare(a)
        else:
            out = cmd_scan(a)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    out["ok"] = True
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
