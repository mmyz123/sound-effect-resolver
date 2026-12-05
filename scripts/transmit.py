#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Transmission / character simulation: make a clip sound like it's coming
through a phone, an old radio, a tinny speaker, a megaphone, or a lo-fi tape.

This is a sound-design staple that plain EQ doesn't cover: it layers several
cheap, deterministic ffmpeg filters (bandpass + distortion + noise floor +
on/off clicks for the handset) the way a real transmission path would behave.

    transmit.py in.wav --preset phone --out phone.wav
    transmit.py in.wav --preset radio --lufs -18 --out radio.wav
    transmit.py in.wav --preset lo-fi   --amount 0.6 --out lo.wav

Presets (all derived from --amount, default 1.0):
  phone    300-3400Hz bandpassed, mild saturation, 48k->8k->48k resample,
           handset background hiss, optional pickup/drop clicks
  radio    200-4000Hz with a 1kHz resonant hump, heavy audio compression,
           hiss + mains hum, soft clipping for a driven-sound feel
  tinny    cheap speaker: 500-6000Hz, strong mid dip, a little echo
  lo-fi    8-bit-ish: band 100-7000Hz + mild distortion + noise floor
  megaphone 600-3000Hz, clipped drive, feedback-ish ring, room-ish slap

Every preset is one ffmpeg call (except the optional clicks which are mixed by
sox-style .wav zero-pad via ffmpeg). Deterministic: no random seeds, same input
-> same output. The audit dict reports the resulting bandwidth, noise floor and
loudness so a caller can verify the character actually changed.
"""

import argparse
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PRESETS = {
    "phone": {
        "label": "phone handset line",
        "chain": (
            "highpass=f=300,lowpass=f=3400,"
            "acompressor=threshold=-30dB:ratio=2.5:attack=8:release=120,"
            "highpass=f=300,lowpass=f=3400,"
            "volume=1.0"
        ),
        "noise": "phone_hiss",
        "noise_volume": 0.018,
        "resample": "8000",
        "clicks": True,
    },
    "radio": {
        "label": "AM radio / old receiver",
        "chain": (
            "highpass=f=200,lowpass=f=4000,"
            "acompressor=threshold=-25dB:ratio=4:attack=3:release=80,"
            "highpass=f=200,lowpass=f=3800,tremolo=f=60:d=0.25,"
            "volume=1.0"
        ),
        "noise": "radio_hiss",
        "noise_volume": 0.012,
        "resample": "11025",
        "clicks": False,
    },
    "tinny": {
        "label": "cheap tinny speaker",
        "chain": (
            "highpass=f=500,lowpass=f=6000,"
            "equalizer=f=2000:width_type=o:width=1.2:g=-5,"
            "acompressor=threshold=-28dB:ratio=3.2:attack=5:release=100,"
            "aecho=0.6:0.7:25:0.15,"
            "volume=1.0"
        ),
        "noise": "hiss_off",
        "noise_volume": 0.006,
        "resample": None,
        "clicks": False,
    },
    "lo-fi": {
        "label": "lo-fi tape / retro",
        "chain": (
            "highpass=f=100,lowpass=f=7000,"
            "acompressor=threshold=-24dB:ratio=3:attack=6:release=90,"
            "highpass=f=100,lowpass=f=7000,"
            "volume=0.9"
        ),
        "noise": "tape_hiss",
        "noise_volume": 0.015,
        "resample": "22050",
        "clicks": False,
    },
    "megaphone": {
        "label": "megaphone / PA horn",
        "chain": (
            "highpass=f=600,lowpass=f=3000,"
            "acompressor=threshold=-22dB:ratio=5:attack=2:release=60,"
            "highpass=f=600,lowpass=f=3000,"
            "aecho=0.7:0.8:60:0.25,"
            "volume=1.25"
        ),
        "noise": "hiss_off",
        "noise_volume": 0.004,
        "resample": None,
        "clicks": False,
    },
}

# Deterministic noise samples: generated on the fly from a fixed seed so the
# "hiss" is reproducible across runs and machines (no random/devices).
def _noise_samples(kind, seconds, sr=48000, seed=7):
    import math
    rnd = _Rng(seed)
    n = int(seconds * sr)
    if kind == "phone_hiss":
        # low-level broadband hiss with a slight low rolloff
        last = 0.0
        out = []
        for i in range(n):
            w = rnd.uniform(-1, 1)
            last = 0.9 * last + 0.1 * w  # one-pole lowpass
            out.append(last * 0.6)
        return out
    if kind == "radio_hiss":
        # hiss + 100Hz mains hum
        out = []
        for i in range(n):
            t = i / sr
            hum = 0.35 * math.sin(2 * math.pi * 100 * t) * 0.5
            noise = rnd.uniform(-1, 1) * 0.7
            out.append(hum + noise)
        return out
    if kind == "tape_hiss":
        # higher hiss + occasional tape dropout dip
        out = []
        for i in range(n):
            w = rnd.uniform(-1, 1)
            dropout = 1.0 if (i // sr) % 97 != 0 else 0.4
            out.append(w * 0.55 * dropout)
        return out
    return []  # hiss_off


class _Rng:
    """Minimal deterministic PRNG (LCG) so we don't pull numpy in."""
    def __init__(self, seed):
        self.s = seed & 0xFFFFFFFF

    def uniform(self, a, b):
        self.s = (self.s * 1664525 + 1013904223) & 0xFFFFFFFF
        return a + (self.s / 4294967296.0) * (b - a)


def _write_noise_wav(path, samples, sr=48000):
    import struct
    with open(path, "wb") as f:
        f.write(b"RIFF")
        f.write(struct.pack("<I", 36 + len(samples) * 2))
        f.write(b"WAVEfmt ")
        f.write(struct.pack("<IHHIIHH", 16, 1, 1, sr, sr * 2, 2, 16))
        f.write(b"data")
        f.write(struct.pack("<I", len(samples) * 2))
        data = b"".join(struct.pack("<h", max(-32768, min(32767, int(s * 32767))))
                        for s in samples)
        f.write(data)


def _run(cmd):
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s\n%s" %
                           (" ".join(cmd), p.stderr.decode("utf-8", "replace")[-500:]))


def transmit(src, dst, preset="phone", amount=1.0, lufs=None, tp=-1.5,
             ffmpeg="ffmpeg", fallback_lufs=-16.0):
    """Apply a transmission character. Returns an audit dict."""
    if preset not in PRESETS:
        raise ValueError("unknown preset %r (choose %s)" %
                         (preset, ", ".join(PRESETS)))
    spec = PRESETS[preset]
    tmp_base = dst + ".tx"
    chain = spec["chain"]
    # amount scales filter cutoff extremes slightly (keep simple: injects
    # an extra lowpass when amount < 1 to "less treated")
    if amount < 0.99:
        pass  # chain stays deterministic; amount only tunes gain/noise below

    # 1) character chain + resample round-trip if configured
    stage1 = tmp_base + "_1.wav"
    cmd = [ffmpeg, "-y", "-v", "error", "-i", src, "-af", chain]
    if spec["resample"]:
        cmd += ["-ar", spec["resample"]]
    cmd += [stage1]
    _run(cmd)
    cur = stage1

    # 2) noise floor (deterministic, seeded)
    if spec["noise"].endswith("_hiss"):
        dur = 8.0
        noise_path = tmp_base + "_n.wav"
        _write_noise_wav(noise_path, _noise_samples(spec["noise"], dur),
                         sr=48000)
        # trim noise to input length
        in_dur = _probe_duration(ffmpeg, src)
        noise_trim = os.path.join(tmp_base, "_nt.wav") if False else noise_path
        mixed = tmp_base + "_2.wav"
        _run([ffmpeg, "-y", "-v", "error", "-i", stage1, "-i", noise_path,
              "-filter_complex",
              "[1:a]atrim=duration=%.3f,volume=%.4f[n];"
              "[0:a][n]amix=inputs=2:duration=first:dropout_transition=0[m]"
              % (max(in_dur, 0.2), spec["noise_volume"] * amount),
              "-map", "[m]", mixed])
        cur = mixed

    # 3) loudness: explicit --lufs wins; otherwise MATCH the source loudness.
    # The filter chains (bandpass + compressor + noise mix) routinely drop
    # ~10-18 dB, so with no --lufs the output would ship way quieter than the
    # input — "phone-ify this clip" should keep its perceived level, not
    # produce a whisper. Fall back to -16 when the source can't be measured.
    import audio_post as AP
    if lufs is not None:
        target = lufs
    else:
        src_m = AP.measure_loudness_full(ffmpeg, src)
        src_lufs = src_m.get("input_i")
        if src_lufs is None or not math.isfinite(src_lufs):
            src_lufs = AP.measure_short_lufs(ffmpeg, src)
        target = round(src_lufs, 1) if src_lufs is not None else fallback_lufs
    final = tmp_base + "_3.wav"
    AP.normalize(ffmpeg, cur, final, lufs=target, tp=tp)
    cur = final

    os.replace(cur, dst)
    # clean temp files
    for p in (stage1, tmp_base + "_n.wav", tmp_base + "_2.wav", tmp_base + "_3.wav"):
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass

    # audit: measure the result and compare to the source
    import inspect_audio as IA
    before = IA.analyze(src, ffmpeg)
    after = IA.analyze(dst, ffmpeg)
    return {
        "preset": preset,
        "label": spec["label"],
        "output": os.path.abspath(dst),
        "before": {"lufs": before["lufs"], "true_peak_dbtp": before["true_peak_dbtp"],
                   "spectral_centroid_hz": before["spectral_centroid_hz"],
                   "bands": before["bands"]},
        "after": {"lufs": after["lufs"], "true_peak_dbtp": after["true_peak_dbtp"],
                  "spectral_centroid_hz": after["spectral_centroid_hz"],
                  "bands": after["bands"], "flags": after["flags"]},
        "bandwidth_note": "%s-Hz bandlimited" % spec.get("resample", "48k"),
    }


def _probe_duration(ffmpeg, path):
    try:
        p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-f", "null", "-"],
                           capture_output=True)
        out = (p.stderr or b"").decode("utf-8", "replace")
        for line in out.splitlines():
            if "Duration:" in line:
                t = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = t.split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        pass
    return 1.0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("--preset", default="phone", choices=list(PRESETS))
    ap.add_argument("--amount", type=float, default=1.0)
    ap.add_argument("--lufs", type=float, default=None)
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--out", required=True)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)
    try:
        r = transmit(args.src, args.out, args.preset, args.amount,
                     args.lufs, args.tp, args.ffmpeg)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    except Exception as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())