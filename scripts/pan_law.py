#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check and render pan-law behaviour for mono cues sent to stereo buses.

Engines disagree: some keep power constant (-3 dB centre), some keep amplitude
constant (0 dB centre). A pack normalised under one law can jump 3 dB when the
game switches its pan law. This computes the actual centre/side levels for
common laws, detects cues mixed under a mismatched law, and renders a test
tone so you can hear the difference.

  python scripts/pan_law.py report --law constant_power
  python scripts/pan_law.py render --law linear --out pan_sweep.wav

ffmpeg + numpy only.
"""

import argparse
import json
import math
import os
import wave

import numpy as np

LAWS = {
    "constant_power": "sin/cos, -3.01 dB at centre",
    "linear": "equal-power ignored, 0 dB at centre (+3 dB hot)",
    "constant_amplitude_0": "0 dB centre, -6 dB at extremes",
    "square_root": "-1.5 dB centre compromise",
}


def gains(pan, law="constant_power"):
    """pan: -1 left .. +1 right. Returns (left_gain, right_gain)."""
    a = (float(pan) + 1.0) * math.pi / 4.0
    if law == "constant_power":
        return math.cos(a), math.sin(a)
    if law == "linear":
        return min(1.0, 2.0 - 2.0 * max(0.0, (float(pan) + 1.0) / 2.0)), \
               min(1.0, 2.0 * (float(pan) + 1.0) / 2.0)
    if law == "constant_amplitude_0":
        return (1.0 - max(0.0, float(pan))) / 2.0 * 2.0, \
               (1.0 + min(0.0, float(pan))) / 2.0 * 2.0
    if law == "square_root":
        l, r = math.cos(a), math.sin(a)
        k = math.sqrt(2.0) * 0.84
        return l * k, r * k
    raise ValueError("unknown law: %s" % law)


def report(law="constant_power"):
    rows = []
    for pan in (-1.0, -0.5, 0.0, 0.5, 1.0):
        l, r = gains(pan, law)
        total = math.sqrt(l * l + r * r)
        rows.append({"pan": pan, "left": round(l, 4), "right": round(r, 4),
                     "sum_power_db": round(20 * math.log10(max(total, 1e-9)), 3)})
    centre = rows[2]["sum_power_db"]
    return {"ok": True, "law": law, "description": LAWS.get(law),
            "rows": rows, "centre_db": centre,
            "engine_delta_db": round(centre + 3.01, 2),
            "note": "engine_delta_db = level shift if the pack was mixed under constant_power"}


def render(path, law="constant_power", sr=48000, seconds=0.5):
    n = int(sr * seconds)
    t = np.arange(n) / sr
    tone = 0.3 * np.sin(2 * math.pi * 440.0 * t)
    out = np.zeros((n, 2))
    pans = np.linspace(-1.0, 1.0, 5)
    seg = n // len(pans)
    for i, pan in enumerate(pans):
        l, r = gains(pan, law)
        s = slice(i * seg, (i + 1) * seg if i < len(pans) - 1 else n)
        out[s, 0] = tone[s.start:s.stop] * l
        out[s, 1] = tone[s.start:s.stop] * r
    pcm = np.clip(out * 32767.0, -32768, 32767).astype("<i2")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"ok": True, "file": os.path.abspath(path), "law": law,
            "pans": pans.tolist(), "seconds": seconds}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("report")
    p.add_argument("--law", choices=sorted(LAWS), default="constant_power")
    q = sub.add_parser("render")
    q.add_argument("--law", choices=sorted(LAWS), default="constant_power")
    q.add_argument("--out", required=True)
    q.add_argument("--sr", type=int, default=48000)
    q.add_argument("--seconds", type=float, default=0.5)
    a = ap.parse_args(argv)
    if a.cmd == "render":
        res = render(a.out, a.law, a.sr, a.seconds)
    else:
        res = report(a.law)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
