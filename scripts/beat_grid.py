"""Detect or accept a tempo, snap cue timecodes to the grid, render a click track.

Standard CLI: beat_grid.py CUES.json|CUES.csv [--bpm 120] [--detect-from AUDIO.wav]
              [--grid 1/4|1/8|1/16] [--offset-ms 0] [--out-cues cues.json]
              [--click click.wav] [--duration-ms 4000]
Output: JSON on stdout. No external dependencies beyond numpy.
"""
import argparse
import csv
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
import onset_detect as ON  # noqa: E402


def load_cues(path):
    if not path:
        return []
    if path.lower().endswith(".csv"):
        rows = []
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                ms = r.get("ms") or r.get("at_ms") or r.get("time_ms")
                if ms is None:
                    continue
                rows.append({"id": r.get("id") or r.get("label") or str(len(rows)),
                             "ms": float(ms)})
        return rows
    doc = json.load(open(path, encoding="utf-8"))
    rows = doc.get("cues", doc) if isinstance(doc, dict) else doc
    out = []
    for i, r in enumerate(rows):
        ms = r.get("ms", r.get("at_ms", r.get("time_ms")))
        if ms is None:
            continue
        out.append({"id": str(r.get("id", r.get("label", i))), "ms": float(ms)})
    return out


def detect_bpm(ffmpeg, path, lo=60.0, hi=200.0):
    """Autocorrelation of spectral-flux novelty; returns (bpm, confidence)."""
    sig, sr = IA.decode(ffmpeg, path, 22050)
    times, curve = ON.novelty(np.asarray(sig, dtype=np.float64), sr)
    if len(curve) < 16:
        raise ValueError("audio too short for tempo detection")
    curve = np.asarray(curve, dtype=np.float64)
    curve = curve - float(np.mean(curve))
    norm = float(np.sum(curve * curve)) or 1.0
    # novelty() reports times in milliseconds already.
    hop_ms = (times[1] - times[0]) if len(times) > 1 else 5.0
    best, best_lag = -1e9, None
    for bpm in np.arange(lo, hi + 0.5, 0.5):
        lag = 60000.0 / (bpm * hop_ms)
        li = int(round(lag))
        if li < 2 or 2 * li >= len(curve):
            continue
        score = float(np.sum(curve[:-li] * curve[li:])) / (norm - 0.0)
        if score > best:
            best, best_lag = score, (float(bpm), li)
    if best_lag is None:
        raise ValueError("no usable tempo in range")
    return round(best_lag[0], 2), round(best, 4)


def snap(rows, bpm, grid="1/4", offset_ms=0.0):
    denom = int(grid.split("/")[-1])
    step = 60000.0 / float(bpm) * (4.0 / denom)
    out = []
    for r in rows:
        target = r["ms"] - float(offset_ms)
        k = math.floor(target / step + 0.5)
        snapped = k * step + float(offset_ms)
        out.append({"id": r["id"], "original_ms": round(r["ms"], 2),
                    "snapped_ms": round(snapped, 2),
                    "delta_ms": round(snapped - r["ms"], 2),
                    "grid_index": int(k)})
    return out, round(step, 4)


def click_track(path, bpm, duration_ms, sr=48000, accent_every=4):
    interval = 60000.0 / float(bpm)
    n = int(sr * duration_ms / 1000.0)
    out = np.zeros(n)
    beats = []
    k = 0
    while k * interval < duration_ms:
        at = int(k * interval / 1000.0 * sr)
        length = int(sr * (0.035 if k % accent_every == 0 else 0.022))
        freq = 1320.0 if k % accent_every == 0 else 880.0
        if at < n:
            t = np.arange(min(length, n - at)) / sr
            env = np.exp(-t * 90.0)
            out[at:at + len(t)] += 0.6 * env * np.sin(2 * np.pi * freq * t)
            beats.append(round(k * interval, 2))
        k += 1
    pcm = np.clip(out * 32767.0, -32768, 32767).astype("<i2")
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"file": os.path.abspath(path), "beats": len(beats),
            "first_beats_ms": beats[:8]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cues", nargs="?")
    ap.add_argument("--bpm", type=float)
    ap.add_argument("--detect-from")
    ap.add_argument("--grid", default="1/4", choices=("1/4", "1/8", "1/16"))
    ap.add_argument("--offset-ms", type=float, default=0.0)
    ap.add_argument("--out-cues")
    ap.add_argument("--click")
    ap.add_argument("--duration-ms", type=float, default=4000.0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    source = "argument"
    confidence = None
    if a.detect_from:
        a.bpm, confidence = detect_bpm(a.ffmpeg, a.detect_from)
        source = "detected:" + os.path.abspath(a.detect_from)
    if a.bpm is None:
        raise SystemExit("--bpm or --detect-from is required")
    rows = load_cues(a.cues)
    snapped, step = snap(rows, a.bpm, a.grid, a.offset_ms)
    rep = {"ok": True, "bpm": round(float(a.bpm), 3), "bpm_source": source,
           "confidence": confidence, "grid": a.grid, "step_ms": step,
           "offset_ms": a.offset_ms, "cues": len(rows), "snapped": snapped}
    if a.out_cues:
        with open(a.out_cues, "w", encoding="utf-8") as fh:
            json.dump({"bpm": a.bpm, "grid": a.grid, "cues": snapped},
                      fh, ensure_ascii=False, indent=2)
        rep["out_cues"] = os.path.abspath(a.out_cues)
    if a.click:
        rep["click"] = click_track(a.click, a.bpm, a.duration_ms)
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
