#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Hearing-loss accessibility audit for UI / game sound effects.

Simulates common auditory deficits with deterministic frequency-domain
attenuation and asks two questions: how much of each sound's information
survives, and which pairs of semantically different sounds become confusable.
Profiles are simplified textbook audiograms, not clinical measurements; the
output is advisory and meant to steer redundant cue design.

  python scripts/accessibility.py profiles
  python scripts/accessibility.py audit a.wav b.wav --profile presbycusis_moderate
  python scripts/accessibility.py matrix a.wav b.wav --profile noise_induced
  python scripts/accessibility.py simulate a.wav out.wav --profile presbycusis_mild

numpy + ffmpeg + stdlib only.
"""

import argparse
import json
import os
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import inspect_audio as IA  # noqa: E402
import audibility as AU  # noqa: E402

EDGES = AU.EDGES
NFFT = 2048
HOP = 1024


def profiles():
    return {
        "normal": {"desc": "no attenuation (reference)", "curve": "flat"},
        "presbycusis_mild": {"desc": "age-related mild high-frequency loss",
                             "curve": "-6 dB/oct above 2 kHz, cap -24 dB"},
        "presbycusis_moderate": {"desc": "age-related moderate high-frequency loss",
                                 "curve": "-10 dB/oct above 1 kHz, cap -42 dB"},
        "noise_induced": {"desc": "noise-induced 3-6 kHz notch",
                          "curve": "-28 dB notch 3-6 kHz + mild HF loss"},
        "low_freq_loss": {"desc": "low-frequency loss (e.g. cochlear implant)",
                          "curve": "-32 dB below 500 Hz"},
        "single_ear_right": {"desc": "right-ear deficit / mono monitoring",
                             "curve": "right channel -55 dB"},
    }


def _gain_curve(sr, profile):
    f = np.fft.rfftfreq(NFFT, 1.0 / float(sr))
    db = np.zeros_like(f)
    if profile in ("presbycusis_mild", "presbycusis_moderate"):
        knee, slope, cap = ((2000.0, 6.0, 24.0) if profile == "presbycusis_mild"
                            else (1000.0, 10.0, 42.0))
        above = f > knee
        db[above] = -slope * np.log2(f[above] / knee)
    elif profile == "noise_induced":
        notch = (f >= 3000.0) & (f <= 6000.0)
        db[notch] = -28.0
        above = f > 6000.0
        db[above] = -6.0 * np.log2(f[above] / 6000.0)
    elif profile == "low_freq_loss":
        below = f < 500.0
        db[below] = -32.0 * np.log2(500.0 / np.maximum(f[below], 60.0)) / \
                    np.log2(500.0 / 60.0)
    elif profile == "single_ear_right":
        pass  # channel-domain, handled in apply()
    elif profile != "normal":
        raise ValueError("unknown profile: %s" % profile)
    return 10.0 ** (np.clip(db, -60.0, 0.0) / 20.0)


def _ola(x, gains):
    """Overlap-add frequency-domain gain; keeps length and channels."""
    x = np.asarray(x, dtype=np.float64)
    win = np.hanning(NFFT)
    out = np.zeros_like(x)
    norm = np.zeros_like(x)
    for i in range(0, len(x), HOP):
        seg = x[i:i + NFFT]
        if len(seg) < NFFT:
            seg = np.pad(seg, (0, NFFT - len(seg)))
        spec = np.fft.rfft(seg * win) * gains
        y = np.fft.irfft(spec, NFFT)
        n = min(NFFT, len(x) - i)
        out[i:i + n] += y[:n] * win[:n]
        norm[i:i + n] += win[:n] ** 2
    return out / np.maximum(norm, 1e-9)


def apply(ffmpeg, src, dst, profile="normal"):
    """Render how a clip sounds under a hearing-loss profile."""
    if profile not in profiles():
        return {"ok": False, "error": "unknown profile", "available": sorted(profiles())}
    sig, sr = IA.decode(ffmpeg, src, 48000)
    x = np.asarray(sig, dtype=np.float64)
    gains = _gain_curve(sr, profile)
    y = _ola(x, gains)
    if profile == "single_ear_right":
        y = y * 10.0 ** (-55.0 / 20.0)
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    if peak > 0:
        y = y * min(1.0, 0.95 / peak)
    pcm = np.clip(y * 32767.0, -32768, 32767).astype("<i2")
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return {"ok": True, "profile": profile, "path": os.path.abspath(dst),
            "samples": len(y), "sr": sr, "bytes": os.path.getsize(dst)}


def _band_energy(sig, sr, max_frames=512, normalize=True):
    """24 Bark-band energy distribution; optionally normalised to sum 1."""
    x = np.asarray(sig, dtype=np.float64)
    if len(x) < NFFT:
        x = np.pad(x, (0, NFFT - len(x)))
    win = np.hanning(NFFT)
    total = np.zeros(len(EDGES) - 1)
    frames = 0
    step = max(HOP, max(1, (len(x) - NFFT) // max(1, max_frames)))
    for i in range(0, len(x) - NFFT + 1, step):
        mag = np.abs(np.fft.rfft(x[i:i + NFFT] * win)) ** 2
        freqs = np.fft.rfftfreq(NFFT, 1.0 / float(sr))
        for b in range(len(EDGES) - 1):
            sel = (freqs >= EDGES[b]) & (freqs < EDGES[b + 1])
            total[b] += float(np.sum(mag[sel]))
        frames += 1
        if frames >= max_frames:
            break
    s = float(total.sum())
    return total / s if (normalize and s > 0) else total


def _attenuated(x, sr, profile):
    gains = _gain_curve(sr, profile)
    y = _ola(np.asarray(x, dtype=np.float64), gains)
    if profile == "single_ear_right":
        y = y * 10.0 ** (-55.0 / 20.0)
    return y


def audit(ffmpeg, files, profile="normal"):
    """Per-clip information retention under a hearing-loss profile."""
    if profile not in profiles():
        return {"ok": False, "error": "unknown profile", "available": sorted(profiles())}
    rows = []
    for path in files:
        sig, sr = IA.decode(ffmpeg, path, 48000)
        x = np.asarray(sig, dtype=np.float64)
        heard_x = _attenuated(x, sr, "normal" if profile == "single_ear_right" else profile)
        base = _band_energy(x, sr, normalize=False)
        heard = _band_energy(heard_x, sr, normalize=False)
        # UI cue identity lives mostly above 2 kHz (transient / attack cues),
        # so high-band survival dominates. Low bands and total energy still
        # count, but cannot mask the loss of the distinguishing texture.
        edges_arr = np.asarray(EDGES[:-1])
        hf, lf = edges_arr >= 2000, edges_arr < 2000
        hf_keep = float(np.mean(np.clip(
            heard[hf] / np.maximum(base[hf], 1e-9), 0.0, 1.0)))
        lf_keep = float(np.mean(np.clip(
            heard[lf] / np.maximum(base[lf], 1e-9), 0.0, 1.0)))
        overall = float(np.sum(heard) / max(1e-12, np.sum(base)))
        retention = round(max(0.0, min(1.0,
                                       0.60 * hf_keep + 0.25 * lf_keep +
                                       0.15 * min(1.0, overall))), 3)
        ratio = heard / np.maximum(base, 1e-9)
        retained = ["%d-%d" % (EDGES[i], EDGES[i + 1])
                    for i in range(len(ratio)) if ratio[i] >= 0.5]
        lost = ["%d-%d" % (EDGES[i], EDGES[i + 1])
                for i in range(len(ratio)) if ratio[i] < 0.25]
        risk = "SPATIAL_RISK" if profile == "single_ear_right" else \
               "OK" if retention >= 0.75 else \
               "DEGRADED" if retention >= 0.5 else "UNUSABLE"
        advice = []
        if lost:
            advice.append("add redundant cue below %s Hz or lengthen the sound" %
                          lost[0].split("-")[0])
        if retention < 0.5:
            advice.append("do not rely on this cue alone for critical feedback")
        if profile == "single_ear_right":
            advice.append("spatial cue is lost; never pan a critical alert to one side only")
        rows.append({"file": os.path.abspath(path), "profile": profile,
                     "information_retention": retention, "risk": risk,
                     "retained_bands": retained, "lost_bands": lost,
                     "advice": advice})
    worst = sorted(rows, key=lambda r: r["information_retention"])
    return {"ok": True, "profile": profile, "profile_info": profiles()[profile],
            "clips": len(rows), "rows": rows,
            "worst": [r["file"] for r in worst[:3]],
            "note": "simplified audiogram model; advisory, not clinical"}


def matrix(ffmpeg, files, profile="normal"):
    """Find pairs that are distinct normally but confusable with hearing loss."""
    if len(files) < 2:
        return {"ok": False, "error": "need at least two clips"}
    feats = []
    for path in files:
        sig, sr = IA.decode(ffmpeg, path, 48000)
        x = np.asarray(sig, dtype=np.float64)
        feats.append({"file": path, "sr": sr,
                      "normal": _band_energy(x, sr),
                      "heard": _band_energy(_attenuated(x, sr, profile), sr)})

    def dist(a, b):
        la, lb = np.log(a + 1e-6), np.log(b + 1e-6)
        la, lb = la - la.mean(), lb - lb.mean()
        return float(1.0 - np.dot(la, lb) /
                     (np.linalg.norm(la) * np.linalg.norm(lb) + 1e-12))

    pairs, confusable = [], []
    for i in range(len(feats)):
        for j in range(i + 1, len(feats)):
            dn = dist(feats[i]["normal"], feats[j]["normal"])
            dh = dist(feats[i]["heard"], feats[j]["heard"])
            row = {"a": os.path.basename(feats[i]["file"]),
                   "b": os.path.basename(feats[j]["file"]),
                   "normal_distance": round(dn, 3),
                   "heard_distance": round(dh, 3),
                   "degradation": round(dn - dh, 3)}
            pairs.append(row)
            if dn >= 0.25 and dh < 0.18:
                confusable.append(row)
    return {"ok": True, "profile": profile, "pair_count": len(pairs),
            "confusable_count": len(confusable), "confusable": confusable,
            "pairs": pairs,
            "note": "distance on 24 Bark bands; <0.18 = likely confusable"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("profiles", help="list simulated hearing profiles")

    def common(p):
        p.add_argument("--profile", default="presbycusis_moderate",
                       choices=sorted(profiles()))
        p.add_argument("--ffmpeg", default="ffmpeg")

    p = sub.add_parser("audit", help="information retention per clip")
    p.add_argument("files", nargs="+")
    common(p)
    p = sub.add_parser("matrix", help="pairs confused under hearing loss")
    p.add_argument("files", nargs="+")
    common(p)
    p = sub.add_parser("simulate", help="render the attenuated audio")
    p.add_argument("src")
    p.add_argument("dst")
    common(p)

    a = ap.parse_args(argv)
    if a.cmd == "profiles":
        out = {"ok": True, "count": len(profiles()), "profiles": profiles()}
    elif a.cmd == "audit":
        out = audit(a.ffmpeg, a.files, a.profile)
    elif a.cmd == "matrix":
        out = matrix(a.ffmpeg, a.files, a.profile)
    elif a.cmd == "simulate":
        out = apply(a.ffmpeg, a.src, a.dst, a.profile)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
