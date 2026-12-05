#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Seamless ambience loops: auto-find a loop point and crossfade the seam.

A naive loop (play the file twice) clicks because the end sample does not
meet the start sample. This tool searches the tail of the clip for the window
that best matches its head, then equal-power crossfades that window into the
head so the last sample flows into the first. When no good seam exists (e.g. a
bell with a long decay) it says so instead of pretending the loop is clean.

  python scripts/loopify.py rain.wav --out rain_loop.wav --crossfade 300
  python scripts/loopify.py wind.wav --start-ms 500 --end-ms 4200 --json

ffmpeg + stdlib only.
"""

import argparse
import json
import math
import os
import struct
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import audio_post as AP  # noqa: E402
import inspect_audio as IA  # noqa: E402

SR = 48000


def _write_wav24(path, samples, sr=SR):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(sr)
        frames = bytearray()
        for v in samples:
            x = int(max(-1.0, min(1.0, v)) * 8388607)
            frames += struct.pack("<i", x)[:3]
        w.writeframes(bytes(frames))


def _rms(v):
    if not v:
        return 0.0
    return math.sqrt(sum(x * x for x in v) / len(v))


def _band_profile(v):
    """Five-band energy fractions of a window (scale invariant)."""
    size = 1
    while size < len(v) and size < 4096:
        size <<= 1
    seg = list(v[:size])
    if len(seg) < size:
        seg += [0.0] * (size - len(seg))
    seg = [x * (0.5 - 0.5 * math.cos(2 * math.pi * i / (size - 1)))
           for i, x in enumerate(seg)]
    spec = [abs(x) for x in IA._fft(seg)[:size // 2]]
    total = sum(spec) or 1.0
    edges = (120.0, 500.0, 2000.0, 6000.0)
    out = [0.0] * 5
    for i, m in enumerate(spec):
        f = i * SR / float(size)
        k = 0 if f < edges[0] else 1 if f < edges[1] else \
            2 if f < edges[2] else 3 if f < edges[3] else 4
        out[k] += m
    return [x / total for x in out]


def _seam_metrics(head, tail):
    """Composite seam match: level, spectrum and (for tonal material) waveform.

    Raw waveform correlation alone misjudges stationary noise: two independent
    noise windows correlate ~0 even though crossfading them is inaudible. For
    tonal material the opposite holds — equal band energy does not mean the
    waveform joins smoothly. Blending both with a flatness-independent weight
    handles both cases.
    """
    hr, tr = _rms(head) or 1e-12, _rms(tail) or 1e-12
    level = 1.0 - min(1.0, abs(math.log10(tr / hr)) / 0.5)
    hp, tp = _band_profile(head), _band_profile(tail)
    spectral = 1.0 - min(1.0, sum(abs(a - b) for a, b in zip(hp, tp)) / 1.2)
    hn = math.sqrt(sum(x * x for x in head)) or 1e-12
    tn = math.sqrt(sum(x * x for x in tail)) or 1e-12
    corr = abs(sum(a * b for a, b in zip(head, tail)) / (hn * tn))
    score = 0.45 * level + 0.35 * spectral + 0.20 * corr
    return score, corr, level, spectral


def find_seam(samples, sr, crossfade_ms=250, search_fraction=0.5):
    """Return (end_sample, score, correlation) for the best tail-vs-head seam."""
    w = int(sr * crossfade_ms / 1000.0)
    n = len(samples)
    if w < 16 or n < w * 3:
        raise ValueError("clip too short for a %d ms crossfade" % crossfade_ms)
    head = samples[:w]

    lo = max(w * 2, int(n * (1.0 - search_fraction)))
    hi = n
    best_end, best_score, best_corr = lo, -2.0, 0.0
    step = max(1, w // 8)
    for e in range(lo, hi + 1, step):
        score, corr, _l, _s = _seam_metrics(head, samples[e - w:e])
        if score > best_score:
            best_score, best_end, best_corr = score, e, corr
    return best_end, best_score, best_corr


def make_loop(src, out, crossfade_ms=250, start_ms=None, end_ms=None,
              ffmpeg="ffmpeg", lufs=None, tp=-1.5, search_fraction=0.5):
    """Render a seamless loop; returns a report with seam quality metrics."""
    if not os.path.isfile(src):
        raise FileNotFoundError(src)
    sig, sr = IA.decode(ffmpeg, src, SR)
    n = len(sig)
    w = int(sr * crossfade_ms / 1000.0)
    if w < 16 or n < w * 3:
        raise ValueError("clip too short for a %d ms crossfade" % crossfade_ms)

    s = int((start_ms or 0.0) / 1000.0 * sr)
    corr = None
    if end_ms is not None:
        e = int(end_ms / 1000.0 * sr)
    else:
        e, auto_score, corr = find_seam(sig, sr, crossfade_ms, search_fraction)
    auto = end_ms is None
    e = min(n, max(s + w * 2, e))
    region = sig[s:e]
    L = len(region)

    # Equal-power for correlated material, equal-gain for uncorrelated noise:
    # equal-power on independent noise dips ~3 dB in the middle of the seam.
    if corr is None:
        h, t = region[:w], region[L - w:]
        hn = math.sqrt(sum(x * x for x in h)) or 1e-12
        tn = math.sqrt(sum(x * x for x in t)) or 1e-12
        corr = abs(sum(a * b for a, b in zip(h, t)) / (hn * tn))
    equal_gain = corr < 0.25
    body = list(region[:L - w])
    for i in range(w):
        u = (i + 1) / float(w)
        if equal_gain:
            fade_out, fade_in = 1.0 - u, u
        else:
            fade_out = math.cos(0.5 * math.pi * u)
            fade_in = math.sin(0.5 * math.pi * u)
        body.append(region[L - w + i] * fade_out + region[i] * fade_in)
    out_samples = body

    tmp = out + ".raw.wav"
    _write_wav24(tmp, out_samples, sr)
    if lufs is not None:
        AP.normalize(ffmpeg, tmp, out, lufs=lufs, tp=tp)
        os.remove(tmp)
    else:
        os.replace(tmp, out)

    # Measured seam quality: 20 ms at the head vs 20 ms at the tail. Comparing
    # single samples is meaningless on noise; windowed RMS is not.
    decoded, _ = IA.decode(ffmpeg, out, SR)
    edge = max(16, int(sr * 0.02))
    if len(decoded) >= edge * 2:
        a, b = _rms(decoded[:edge]), _rms(decoded[-edge:])
        seam_delta_db = max(-30.0, min(30.0, 20 * math.log10(
            max(a, 1e-9) / max(b, 1e-9))))
    else:
        seam_delta_db = 0.0
    feat = IA.analyze(out, ffmpeg)
    score = auto_score if auto else None
    return {
        "source": os.path.abspath(src),
        "output": os.path.abspath(out),
        "auto": auto,
        "seam_score": round(score, 4) if score is not None else None,
        "seam_correlation": round(corr, 4) if corr is not None else None,
        "crossfade_mode": "equal_gain" if corr is not None and corr < 0.25
                          else "equal_power",
        "seam_quality": ("good" if score is not None and score >= 0.6 else
                         "weak" if score is not None and score >= 0.4 else
                         "poor" if score is not None else "manual"),
        "loop_start_ms": round(s / sr * 1000.0, 1),
        "loop_end_ms": round(e / sr * 1000.0, 1),
        "crossfade_ms": crossfade_ms,
        "seam_delta_db": round(seam_delta_db, 1),
        "duration_ms": feat["duration_ms"],
        "lufs": feat["lufs"],
        "quality": IA.quality_score(feat),
        "warning": (None if (not auto or score >= 0.4) else
                    "no convincing seam found; verify by ear before shipping"),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--crossfade", type=float, default=250, metavar="MS")
    ap.add_argument("--start-ms", type=float, default=None)
    ap.add_argument("--end-ms", type=float, default=None)
    ap.add_argument("--lufs", type=float, default=None,
                    help="normalize loop to this LUFS (default: keep source level)")
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--search-fraction", type=float, default=0.5)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        r = make_loop(a.src, a.out, a.crossfade, a.start_ms, a.end_ms,
                      a.ffmpeg, a.lufs, a.tp, a.search_fraction)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps(r if a.json else {
        "ok": True, "output": r["output"], "auto": r["auto"],
        "seam_score": r["seam_score"], "seam_quality": r["seam_quality"],
        "duration_ms": r["duration_ms"], "warning": r["warning"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
