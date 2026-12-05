#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reverse-engineer a sound into a description and a SEDS draft.

`nl_to_seds` goes from words to a spec; this goes the other way: hand it a
finished clip and get a plain-language description plus a spec draft that
could regenerate a similar sound. Useful for tagging an unlabelled library or
for turning a reference into a starting point for synthesis.

  python scripts/describe_sfx.py describe sfx.wav
  python scripts/describe_sfx.py seds sfx.wav --out draft.json
  python scripts/describe_sfx.py batch --dir library/sounds --out tags.json

ffmpeg + stdlib only.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402


def describe(ffmpeg, path):
    f = IA.analyze(path, ffmpeg)
    c = f["spectral_centroid_hz"]
    words = []
    if c < 700:
        words.append("dark")
    elif c < 1800:
        words.append("warm")
    elif c < 3500:
        words.append("present")
    else:
        words.append("bright")
    if f["spectral_flatness"] > 0.4:
        words.append("noisy")
    elif f["spectral_flatness"] < 0.12:
        words.append("tonal")
    else:
        words.append("mixed")
    d = f["duration_ms"]
    if d < 120:
        words.append("very short")
    elif d < 400:
        words.append("short")
    elif d < 1500:
        words.append("medium")
    else:
        words.append("long")
    if f["attack_ms"] < 15 and f["decay_ms"] < 400:
        words.append("percussive")
    elif f["decay_ms"] > 600:
        words.append("sustained")
    b = f["bands"]
    if b.get("sub_0_120", 0) > 0.35:
        words.append("boomy")
    if b.get("air_6k_plus", 0) > 0.18:
        words.append("airy")
    lead = ", ".join(words[:4]) if words else "unclassified"
    sentence = "A %s sound" % lead
    if len(words) > 4:
        sentence += " with " + ", ".join(words[4:]) + " character"
    return {"ok": True, "file": os.path.abspath(path),
            "words": words, "description": sentence + ".",
            "features": f}


def seds(ffmpeg, path, name=None):
    f = IA.analyze(path, ffmpeg)
    stem = os.path.splitext(os.path.basename(path))[0]
    entry = {
        "id": name or stem,
        "duration_ms": f["duration_ms"],
        "spectral_centroid_hz": f["spectral_centroid_hz"],
        "spectral_flatness": f["spectral_flatness"],
        "attack_ms": f["attack_ms"],
        "decay_ms": f["decay_ms"],
        "bands": f["bands"],
        "lufs": f["lufs"],
        "true_peak_dbtp": f["true_peak_dbtp"],
        "descriptors": f["descriptors"],
        "reference_file": os.path.abspath(path),
        "note": "reverse-engineered from an existing clip; edit before synthesis",
    }
    return {"ok": True, "schema": "seds/v1", "sound_count": 1,
            "sounds": [entry]}


def batch(ffmpeg, files, out=None):
    rows = []
    for p in files:
        try:
            d = describe(ffmpeg, p)
            rows.append({"file": p, "words": d["words"],
                         "description": d["description"],
                         "centroid_hz": d["features"]["spectral_centroid_hz"],
                         "duration_ms": d["features"]["duration_ms"]})
        except Exception as e:
            rows.append({"file": p, "error": str(e)})
    out_doc = {"ok": True, "count": len(rows), "rows": rows}
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(out_doc, fh, ensure_ascii=False, indent=2)
    return out_doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for name in ("describe", "seds"):
        p = sub.add_parser(name)
        p.add_argument("file")
        p.add_argument("--ffmpeg", default="ffmpeg")
        if name == "seds":
            p.add_argument("--out")
            p.add_argument("--name")
    p = sub.add_parser("batch", help="tag a folder")
    p.add_argument("--dir")
    p.add_argument("files", nargs="*")
    p.add_argument("--out")
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "describe":
        out = describe(a.ffmpeg, a.file)
    elif a.cmd == "seds":
        out = seds(a.ffmpeg, a.file, a.name)
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    elif a.cmd == "batch":
        files = list(a.files or [])
        if a.dir:
            for root, _d, names in os.walk(a.dir):
                for fn in sorted(names):
                    if fn.lower().endswith((".wav", ".ogg", ".mp3")):
                        files.append(os.path.join(root, fn))
        out = batch(a.ffmpeg, sorted(set(files)), a.out)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
