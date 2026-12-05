#!/usr/bin/env python3
"""Deterministic RBJ biquad EQ designer with response plot and offline render."""
import argparse
import hashlib
import json
import math
import os
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

SCHEMA = "sfx.eq.v1"
KINDS = ("lowpass", "highpass", "peaking", "lowshelf", "highshelf", "notch")


def spec_hash(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def validate(spec):
    errs = []
    if not isinstance(spec, dict) or spec.get("schema", SCHEMA) != SCHEMA:
        return {"ok": False, "errors": ["expected schema " + SCHEMA]}
    bands = spec.get("bands")
    if not isinstance(bands, list) or not bands:
        errs.append("bands must be a non-empty array")
        bands = []
    for i, b in enumerate(bands):
        if not isinstance(b, dict):
            errs.append("bands[%d] must be an object" % i)
            continue
        if b.get("type") not in KINDS:
            errs.append("bands[%d].type must be one of %s" % (i, ",".join(KINDS)))
        f = b.get("f0")
        if not isinstance(f, (int, float)) or f <= 0:
            errs.append("bands[%d].f0 must be positive" % i)
        if isinstance(f, (int, float)) and f > 24000:
            errs.append("bands[%d].f0 above 24 kHz" % i)
        q = b.get("q", 0.707)
        if not isinstance(q, (int, float)) or q <= 0.01:
            errs.append("bands[%d].q must be > 0.01" % i)
    return {"ok": not errs, "errors": errs, "bands": len(bands),
            "hash": spec_hash(spec)}


def biquad(kind, f0, sr, gain_db=0.0, q=0.707):
    w0 = 2.0 * math.pi * f0 / sr
    cw, sw = math.cos(w0), math.sin(w0)
    alpha = sw / (2.0 * max(0.01, q))
    A = 10.0 ** (gain_db / 40.0)
    if kind == "lowpass":
        b = [(1 - cw) / 2, 1 - cw, (1 - cw) / 2]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "highpass":
        b = [(1 + cw) / 2, -(1 + cw), (1 + cw) / 2]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "peaking":
        b = [1 + alpha * A, -2 * cw, 1 - alpha * A]
        a = [1 + alpha / A, -2 * cw, 1 - alpha / A]
    elif kind == "lowshelf":
        try:
            root = 2 * math.sqrt(A) * alpha
        except ValueError:
            root = 0.0
        b = [A * ((A + 1) - (A - 1) * cw + root),
             2 * A * ((A - 1) - (A + 1) * cw),
             A * ((A + 1) - (A - 1) * cw - root)]
        a = [(A + 1) + (A - 1) * cw + root,
             -2 * ((A - 1) + (A + 1) * cw),
             (A + 1) + (A - 1) * cw - root]
    elif kind == "highshelf":
        try:
            root = 2 * math.sqrt(A) * alpha
        except ValueError:
            root = 0.0
        b = [A * ((A + 1) + (A - 1) * cw + root),
             -2 * A * ((A - 1) + (A + 1) * cw),
             A * ((A + 1) + (A - 1) * cw - root)]
        a = [(A + 1) - (A - 1) * cw + root,
             2 * ((A - 1) - (A + 1) * cw),
             (A + 1) - (A - 1) * cw - root]
    else:  # notch
        b = [1, -2 * cw, 1]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    return np.array(b) / a[0], np.array(a) / a[0]


def response(b, a, sr, points=512):
    freqs = np.logspace(math.log10(20), math.log10(min(24000, sr / 2 - 1)), points)
    z = np.exp(-2j * math.pi * freqs / sr)
    num = b[0] + b[1] * z + b[2] * z ** 2
    den = a[0] + a[1] * z + a[2] * z ** 2
    return freqs, 20 * np.log10(np.maximum(np.abs(num / den), 1e-9))


def _filter(x, b, a):
    y = np.zeros_like(x)
    z1 = z2 = 0.0
    for i, v in enumerate(x):
        out = b[0] * v + z1
        z1 = b[1] * v - a[1] * out + z2
        z2 = b[2] * v - a[2] * out
        y[i] = out
    return y


def design(spec, sr=48000, svg=None, csv=None):
    v = validate(spec)
    if not v["ok"]:
        return {"ok": False, "error": "INVALID_SPEC", "errors": v["errors"]}
    total = np.zeros(512)
    bands = []
    for band in spec["bands"]:
        b, a = biquad(band["type"], float(band["f0"]), sr,
                      float(band.get("gain_db", 0.0)), float(band.get("q", 0.707)))
        f, db = response(b, a, sr)
        total += db
        bands.append({"type": band["type"], "f0_hz": band["f0"],
                      "gain_db": band.get("gain_db", 0.0),
                      "q": band.get("q", 0.707),
                      "b": [round(float(x), 8) for x in b],
                      "a": [round(float(x), 8) for x in a]})
    rep = {"ok": True, "schema": SCHEMA, "sr": sr, "bands": bands,
           "hash": v["hash"], "gain_at_20hz": round(float(total[0]), 2),
           "gain_at_20khz": round(float(total[-1]), 2),
           "max_gain_db": round(float(np.max(total)), 2),
           "min_gain_db": round(float(np.min(total)), 2)}
    if csv:
        with open(csv, "w", encoding="utf-8") as fh:
            fh.write("hz,db\n")
            for f, db in zip(f, total):
                fh.write("%.2f,%.3f\n" % (f, db))
        rep["csv"] = os.path.abspath(csv)
    if svg:
        xs = np.linspace(0, 680, len(total))
        lo, hi = -24.0, 24.0
        ys = np.clip((hi - total) / (hi - lo), 0, 1) * 200 + 12
        points = " ".join("%.1f,%.1f" % (x, y) for x, y in zip(xs, ys))
        doc = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 680 240" width="680" height="240">'
               '<rect width="680" height="240" fill="#fff"/>'
               '<line x1="0" y1="112" x2="680" y2="112" stroke="#bbb"/>'
               '<polyline fill="none" stroke="#1a73e8" stroke-width="2" points="%s"/>'
               '<text x="8" y="18" font-size="12" fill="#555">%s</text></svg>' % (points, v["hash"]))
        with open(svg, "w", encoding="utf-8") as fh:
            fh.write(doc)
        rep["svg"] = os.path.abspath(svg)
    return rep


def apply_eq(ffmpeg, src, dst, spec, sr=48000):
    v = validate(spec)
    if not v["ok"]:
        return {"ok": False, "error": "INVALID_SPEC", "errors": v["errors"]}
    sig, dec_sr = IA.decode(ffmpeg, src, sr)
    x = np.asarray(sig, dtype=np.float64)
    before = float(np.sqrt(np.mean(x ** 2))) if len(x) else 0.0
    for band in spec["bands"]:
        b, a = biquad(band["type"], float(band["f0"]), dec_sr,
                      float(band.get("gain_db", 0.0)), float(band.get("q", 0.707)))
        x = _filter(x, b, a)
    peak = max(1e-9, float(np.max(np.abs(x))))
    x = x / peak * 0.98
    pcm = np.clip(x * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(dec_sr)
        w.writeframes(pcm.tobytes())
    after = float(np.sqrt(np.mean(x ** 2)))
    return {"ok": True, "file": os.path.abspath(dst), "hash": v["hash"],
            "bands": len(spec["bands"]), "samples": len(x), "sr": dec_sr,
            "rms_before": round(before, 6), "rms_after": round(after, 6)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("design")
    d.add_argument("spec")
    d.add_argument("--svg")
    d.add_argument("--csv")
    d.add_argument("--sr", type=int, default=48000)
    r = sub.add_parser("apply")
    r.add_argument("src")
    r.add_argument("dst")
    r.add_argument("spec")
    r.add_argument("--sr", type=int, default=48000)
    r.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    spec = json.load(open(a.spec, encoding="utf-8"))
    rep = design(spec, a.sr, a.svg, a.csv) if a.cmd == "design" else \
        apply_eq(a.ffmpeg, a.src, a.dst, spec, a.sr)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
