#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Detect transients in a clip and emit timecodes for foley/timeline work.

Pure numpy Spectral Flux + energy novelty with an adaptive threshold. No ML,
no fixed BPM assumption: it works on a single impact, a footstep run or a
whole scene. The output times can be dropped straight into compose.py cues.

Commands:
  detect FILE [--sensitivity 1.0] [--min-gap-ms 80]
  detect FILE --cue-source bank --cue-query "footstep" --cues cues.json
  detect FILE --srt foley.srt
"""

import argparse
import csv
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inspect_audio as IA  # noqa: E402  (amplitude-preserving mono decode)


def novelty(sig, sr, frame_ms=40.0, hop_ms=5.0):
    """Return (times_ms, novelty_curve) for a mono signal."""
    sig = np.asarray(sig, dtype=np.float64)
    frame = max(16, int(sr * frame_ms / 1000.0))
    hop = max(8, int(sr * hop_ms / 1000.0))
    if len(sig) < frame:
        return [], np.zeros(1)
    n_frames = 1 + (len(sig) - frame) // hop
    energies = np.zeros(n_frames)
    fluxes = np.zeros(n_frames)
    prev_mag = None
    for i in range(n_frames):
        block = sig[i * hop:i * hop + frame]
        window = np.hanning(frame)
        energies[i] = np.sqrt(np.mean(block ** 2) + 1e-12)
        mag = np.abs(np.fft.rfft(block * window))
        if prev_mag is not None:
            diff = mag - prev_mag
            fluxes[i] = float(np.sum(diff[diff > 0]))
        prev_mag = mag

    def zscore(v):
        s = float(np.std(v))
        return (v - float(np.mean(v))) / s if s > 1e-12 else np.zeros_like(v)

    # Only rising energy is an onset; a falling edge (sound ending) must not
    # produce a second marker at the tail of the same transient.
    rising = np.maximum(np.diff(energies, prepend=energies[0]), 0.0)
    curve = 0.55 * zscore(fluxes) + 0.45 * zscore(rising)
    # A hard cut at the end of a tone also creates broadband flux, but it is
    # not an onset: require rising energy at the peak frame.
    curve = np.where(rising > 1e-9, curve, -1.0)
    # short smoothing keeps one transient from producing three onsets
    k = 3
    kernel = np.ones(k) / k
    padded = np.pad(curve, (k // 2, k // 2), mode="edge")
    curve = np.convolve(padded, kernel, mode="valid")[:len(curve)]
    times = (np.arange(n_frames) * hop + frame / 2.0) / sr * 1000.0
    return times, curve


def detect(sig, sr, sensitivity=1.0, min_gap_ms=80.0, threshold_ratio=0.35,
           frame_ms=40.0, hop_ms=5.0):
    """Return a list of {ms, strength} onsets, strongest first by time order."""
    times, curve = novelty(sig, sr, frame_ms, hop_ms)
    if not len(times):
        return [], {"frames": 0, "threshold": 0.0, "raw_peaks": 0}
    mean = float(np.mean(curve))
    std = float(np.std(curve))
    threshold = mean + float(sensitivity) * std
    # Local maxima above threshold; keep at least threshold_ratio above it.
    peaks = []
    for i in range(1, len(curve) - 1):
        if curve[i] >= curve[i - 1] and curve[i] > curve[i + 1] and curve[i] > threshold:
            peaks.append(i)
    # Greedy non-max suppression, preferring the stronger neighbour.
    peaks.sort(key=lambda i: curve[i], reverse=True)
    kept = []
    min_gap_frames = max(1, int(min_gap_ms / hop_ms))
    for i in peaks:
        if all(abs(i - j) >= min_gap_frames for j in kept):
            kept.append(i)
    kept.sort()
    peak_max = max((float(curve[i]) for i in kept), default=1.0)
    out = [{"ms": round(float(times[i]), 2),
            "strength": round(max(0.0, min(1.0,
                       (float(curve[i]) - threshold) / max(peak_max - threshold, 1e-9))), 3)}
           for i in kept]
    return out, {"frames": len(times), "threshold": round(threshold, 4),
                 "raw_peaks": len(peaks), "min_gap_ms": min_gap_ms,
                 "sensitivity": sensitivity}


def write_srt(path, onsets, label="foley"):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    def stamp(ms):
        h = int(ms // 3600000)
        m = int(ms % 3600000 // 60000)
        s = int(ms % 60000 // 1000)
        return "%02d:%02d:%02d,%03d" % (h, m, s, int(ms % 1000))
    with open(path, "w", encoding="utf-8") as f:
        for i, item in enumerate(onsets, 1):
            start = item["ms"]
            end = onsets[i]["ms"] if i < len(onsets) else start + 250.0
            f.write("%d\n%s --> %s\n%s\n\n" %
                    (i, stamp(start), stamp(end), label))
    return os.path.abspath(path)


def write_cues(path, onsets, source="bank", query="footstep", end_ms=None):
    cues = []
    for i, item in enumerate(onsets):
        nxt = onsets[i + 1]["ms"] if i + 1 < len(onsets) else end_ms
        cue = {"at_ms": item["ms"], "source": source}
        if source in ("query", "bank", "library"):
            cue["query" if source != "library" else "id"] = query
        if nxt and nxt > item["ms"]:
            cue["duration_ms"] = round(nxt - item["ms"], 1)
        cues.append(cue)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"cues": cues}, f, ensure_ascii=False, indent=2)
    return os.path.abspath(path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="detect", choices=["detect"])
    ap.add_argument("src")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--sensitivity", type=float, default=1.0)
    ap.add_argument("--min-gap-ms", type=float, default=80.0)
    ap.add_argument("--frame-ms", type=float, default=40.0)
    ap.add_argument("--hop-ms", type=float, default=5.0)
    ap.add_argument("--srt")
    ap.add_argument("--csv")
    ap.add_argument("--cues")
    ap.add_argument("--cue-source", default="bank",
                    choices=["bank", "query", "library", "file"])
    ap.add_argument("--cue-query", default="footstep")
    ap.add_argument("--cue-file")
    a = ap.parse_args(argv)

    sig, sr = IA.decode(a.ffmpeg, a.src)
    onsets, meta = detect(sig, sr, a.sensitivity, a.min_gap_ms,
                          frame_ms=a.frame_ms, hop_ms=a.hop_ms)
    result = {"file": os.path.abspath(a.src), "duration_ms":
              round(len(sig) / sr * 1000, 2), "count": len(onsets),
              "onsets": onsets, "meta": meta}
    if a.srt:
        result["srt"] = write_srt(a.srt, onsets)
    if a.csv:
        os.makedirs(os.path.dirname(os.path.abspath(a.csv)) or ".", exist_ok=True)
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["ms", "strength"])
            w.writeheader()
            w.writerows(onsets)
        result["csv"] = os.path.abspath(a.csv)
    if a.cues:
        source = a.cue_source
        query = a.cue_file if (source == "file" and a.cue_file) else a.cue_query
        result["cues"] = write_cues(a.cues, onsets, source, query,
                                    len(sig) / sr * 1000)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
