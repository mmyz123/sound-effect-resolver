#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Find visual events in a video and emit foley timecodes.

Samples low-resolution grayscale frames with ffmpeg, scores frame-to-frame
change (pixel difference + luma jump), then applies adaptive peak picking.
Useful for matching footsteps/impacts to picture without manual scrubbing.
No CV model, no GPU, deterministic for a given video and fps.

  python scripts/video_align.py clip.mp4 --out events.json --fps 4
  python scripts/video_align.py clip.mp4 --cues cues.json --cue-query footstep
"""

import argparse
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import onset_detect as OD  # noqa: E402 (SRT/cues writers)


def frame_scores(ffmpeg, video, fps=4.0, width=96):
    vf = "fps=%.4f,scale=%d:%d:flags=fast_bilinear" % (fps, width, width)
    p = subprocess.run([ffmpeg, "-v", "error", "-i", video, "-vf", vf,
                        "-pix_fmt", "gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg frame decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    n_bytes = width * width
    usable = len(p.stdout) // n_bytes * n_bytes
    if usable < n_bytes * 2:
        raise ValueError("video has fewer than two decodable frames")
    frames = np.frombuffer(p.stdout[:usable], dtype=np.uint8).reshape(-1, width, width)
    return frames.astype(np.float64), fps


def detect_events(ffmpeg, video, fps=4.0, sensitivity=1.0, min_gap_ms=250.0):
    frames, fps = frame_scores(ffmpeg, video, fps)
    diff = np.mean(np.abs(frames[1:] - frames[:-1]), axis=(1, 2))
    luma = np.abs(frames[1:].mean(axis=(1, 2)) - frames[:-1].mean(axis=(1, 2)))
    score = diff + 0.45 * luma
    mean = float(np.mean(score))
    std = float(np.std(score))
    threshold = mean + float(sensitivity) * std
    peaks = [i for i in range(1, len(score) - 1)
             if score[i] >= score[i - 1] and score[i] > score[i + 1]
             and score[i] > threshold]
    peaks.sort(key=lambda i: score[i], reverse=True)
    gap = max(1, int(min_gap_ms / (1000.0 / fps)))
    kept = []
    for i in peaks:
        if all(abs(i - j) >= gap for j in kept):
            kept.append(i)
    kept.sort()
    peak_max = max((float(score[i]) for i in kept), default=1.0)
    events = [{"ms": round((i + 1) * 1000.0 / fps, 2),
               "strength": round(max(0.0, min(1.0,
                                  (float(score[i]) - threshold) /
                                  max(peak_max - threshold, 1e-9))), 3)}
              for i in kept]
    return events, {"fps": fps, "frames": len(frames),
                    "threshold": round(threshold, 3),
                    "sensitivity": sensitivity, "min_gap_ms": min_gap_ms}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--out")
    ap.add_argument("--fps", type=float, default=4.0)
    ap.add_argument("--sensitivity", type=float, default=1.0)
    ap.add_argument("--min-gap-ms", type=float, default=250.0)
    ap.add_argument("--cues")
    ap.add_argument("--cue-source", default="bank")
    ap.add_argument("--cue-query", default="footstep")
    ap.add_argument("--srt")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    events, meta = detect_events(a.ffmpeg, a.video, a.fps, a.sensitivity,
                                 a.min_gap_ms)
    result = {"video": os.path.abspath(a.video), "count": len(events),
              "events": events, "meta": meta}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        result["out"] = os.path.abspath(a.out)
    if a.cues:
        result["cues"] = OD.write_cues(a.cues, events, a.cue_source, a.cue_query)
    if a.srt:
        result["srt"] = OD.write_srt(a.srt, events, "foley")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
