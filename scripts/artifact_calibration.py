#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""False-positive calibration for artifact_detector with a synthetic labelled set.

artifact_detector has fixed thresholds but no measured false-positive rate.
This generates clean control signals and known-artifact signals (clipped, DC,
gated, quantised) in memory, runs the detector on each, and reports the false
positive / true positive rates at the current thresholds. The controls are
synthesised here — they are NOT a substitute for real mastered audio.

  python scripts/artifact_calibration.py calibrate --out cal.json
  python scripts/artifact_calibration.py calibrate --threshold 0.5

numpy + ffmpeg optional (uses artifact_detector if present).
"""

import argparse
import json
import os
import sys
import tempfile
import wave

import numpy as np  # noqa: E402

SR = 48000
DUR = 0.5


def _write(path, x):
    with wave.open(path, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(np.clip(x * 32767, -32768, 32767).astype("<i2").tobytes())


def _make_cases():
    rng = np.random.default_rng(20261204)
    t = np.arange(int(SR * DUR)) / float(SR)
    clean = 0.25 * (np.sin(2 * np.pi * 220 * t) +
                    0.4 * np.sin(2 * np.pi * 440 * t)) + \
            0.02 * rng.standard_normal(len(t))
    cases = [("clean", clean, False)]
    cases.append(("clean_silence", np.zeros(len(t)) + 0.001 * rng.standard_normal(len(t)), False))
    cases.append(("clipped", np.clip(clean * 6.0, -1.0, 1.0), True))
    cases.append(("dc", clean + 0.3, True))
    gated = clean.copy()
    gated[int(0.2 * SR):int(0.3 * SR)] = 0.0
    cases.append(("gated", gated, True))
    cases.append(("quantised", np.round(clean * 8) / 8.0, True))
    return cases


def calibrate(threshold=0.5, ffmpeg="ffmpeg"):
    try:
        import artifact_detector as AD
    except ImportError:
        return {"ok": False, "error": "artifact_detector unavailable"}
    work = tempfile.mkdtemp(prefix="sfx_artifact_cal_")
    tp = fp = pos = neg = 0
    details = []
    for name, sig, has_artifact in _make_cases():
        p = os.path.join(work, name + ".wav")
        _write(p, sig)
        try:
            rep = AD.scan(ffmpeg, p)
        except Exception as exc:
            details.append({"case": name, "error": str(exc)})
            continue
        flags = rep.get("findings") or rep.get("flags") or rep.get("artifacts") or []
        if not isinstance(flags, list):
            flags = [flags]
        score = float(rep.get("score", len(flags) / max(1, len(flags) + 1)))
        fired = bool(flags) or score >= threshold
        if has_artifact:
            pos += 1
            tp += 1 if fired else 0
        else:
            neg += 1
            fp += 1 if fired else 0
        details.append({"case": name, "expected_artifact": has_artifact,
                        "fired": fired, "flags": flags if isinstance(flags, list) else str(flags),
                        "score": score})
    return {"ok": True, "threshold": threshold,
            "positive_cases": pos, "negative_cases": neg,
            "true_positive_rate": round(tp / max(1, pos), 4),
            "false_positive_rate": round(fp / max(1, neg), 4),
            "details": details,
            "advisory": "controls are synthetic; measure again on real mastered audio "
                        "before treating rates as production estimates",
            "verdict": "OK" if fp == 0 and tp == pos else "CALIBRATE"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["calibrate"])
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    rep = calibrate(args.threshold, args.ffmpeg)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
