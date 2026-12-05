#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Encode mono sources to Ambisonics FOA or 5.1/7.1 channel beds.

FOA uses SN3D normalization / ACN channel order (W, X, Y, Z). Multichannel
beds use vector-based panning across standard loudspeaker angles with an LFE
low-pass feed. Pure numpy + wave, no middleware required.

  python scripts/ambisonic.py sound.wav --out foa.wav --format foa --azimuth 45
  python scripts/ambisonic.py sound.wav --out bed51.wav --format 51 --azimuth -60
  python scripts/ambisonic.py --sources plan.json --out bed.wav --format 71
"""

import argparse
import json
import math
import os
import subprocess
import sys
import wave

import numpy as np

SPEAKERS = {
    "51": [("L", -30.0), ("R", 30.0), ("C", 0.0), ("LFE", 0.0),
           ("Ls", -110.0), ("Rs", 110.0)],
    "71": [("L", -30.0), ("R", 30.0), ("C", 0.0), ("LFE", 0.0),
           ("Ls", -110.0), ("Rs", 110.0), ("Lrs", -150.0), ("Rrs", 150.0)],
}
CHANNELS = {"foa": ["W", "X", "Y", "Z"], **{k: [n for n, _ in v]
                                            for k, v in SPEAKERS.items()}}


def decode(ffmpeg, path, sr):
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 4:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy()


def write_multichannel(path, matrix, sr):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    peak = float(np.max(np.abs(matrix))) if matrix.size else 0.0
    if peak > 0.98:
        matrix = matrix * (0.98 / peak)
    pcm = np.clip(matrix * 32767.0, -32768, 32767).astype("<i2")
    n, ch = matrix.shape
    with wave.open(path, "wb") as w:
        w.setnchannels(ch)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(np.ascontiguousarray(pcm.T).tobytes())
    return {"file": os.path.abspath(path), "channels": ch, "samples": n}


def _lowpass(x, sr, fc=120.0):
    a = math.exp(-2 * math.pi * fc / sr)
    out = np.empty_like(x)
    prev = 0.0
    for i, v in enumerate(x):
        prev = (1 - a) * v + a * prev
        out[i] = prev
    return out


def encode(source, sr, fmt, azimuth=0.0, elevation=0.0, distance=1.0):
    az = math.radians(float(azimuth))
    el = math.radians(float(elevation))
    gain = 1.0 / max(1.0, float(distance))
    s = source * gain
    if fmt == "foa":
        # SN3D: W omnidirectional, X front, Y left, Z up.
        w = s * 0.7071
        x = s * math.cos(el) * math.cos(az) * 0.5
        y = s * math.cos(el) * math.sin(az) * 0.5
        z = s * math.sin(el) * 0.5
        matrix = np.stack([w, x, y, z], axis=1)
    elif fmt in SPEAKERS:
        cols = []
        for name, angle in SPEAKERS[fmt]:
            if name == "LFE":
                cols.append(_lowpass(s, sr) * 0.1)
                continue
            diff = abs(((azimuth - angle + 180) % 360) - 180)
            weight = max(0.0, math.cos(math.radians(min(90.0, diff)))) ** 2
            cols.append(s * weight)
        matrix = np.stack(cols, axis=1)
    else:
        raise ValueError("unknown format: %s" % fmt)
    return matrix


def render(sources, sr, fmt):
    """sources: [{file/array, azimuth, elevation, distance}]."""
    out = None
    for src in sources:
        sig = src.get("samples")
        if sig is None:
            raise ValueError("each source needs samples or a pre-decoded array")
        m = encode(np.asarray(sig, dtype=np.float64), sr, fmt,
                   src.get("azimuth", 0.0), src.get("elevation", 0.0),
                   src.get("distance", 1.0))
        if out is None:
            out = m
        else:
            n = min(len(out), len(m))
            out = out[:n] + m[:n]
    names = CHANNELS[fmt]
    rms = [round(float(np.sqrt(np.mean(out[:, i] ** 2))), 5)
           for i in range(out.shape[1])]
    return out, {"format": fmt, "channels": dict(zip(names, rms)),
                 "channel_order": names, "convention":
                 "SN3D/ACN" if fmt == "foa" else "vector pan + LFE lowpass"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", nargs="?")
    ap.add_argument("--sources", help="JSON list of {file,azimuth,...}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--format", choices=sorted(CHANNELS), default="foa")
    ap.add_argument("--azimuth", type=float, default=0.0)
    ap.add_argument("--elevation", type=float, default=0.0)
    ap.add_argument("--distance", type=float, default=1.0)
    ap.add_argument("--sr", type=int, default=48000)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.sources:
        with open(a.sources, encoding="utf-8") as f:
            spec = json.load(f)
        sources = []
        for item in spec:
            sig = decode(a.ffmpeg, item["file"], a.sr)
            sources.append({**item, "samples": sig})
    else:
        if not a.src:
            ap.error("provide SRC or --sources")
        sources = [{"file": a.src, "samples": decode(a.ffmpeg, a.src, a.sr),
                    "azimuth": a.azimuth, "elevation": a.elevation,
                    "distance": a.distance}]
    matrix, rep = render(sources, a.sr, a.format)
    rep["output"] = write_multichannel(a.out, matrix, a.sr)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
