#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Conservative, deterministic repair for imperfect recordings.

Three independent operations, applied in order: DC removal, clipped-sample
interpolation, and spectral-subtraction denoising. This is a usable prototype,
not a replacement for a dedicated restoration tool: it removes steady noise
and single-sample clipping, and says so in its report.

  python scripts/audio_repair.py bad.wav --out clean.wav --denoise --declip --dc
  python scripts/audio_repair.py bad.wav --out clean.wav --noise-start 0 --noise-end 250
"""

import argparse
import json
import math
import os
import subprocess
import sys
import wave

import numpy as np


def decode(ffmpeg, path, sr=48000):
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-ac", "1",
                        "-ar", str(sr), "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 4:
        raise RuntimeError("decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    return np.frombuffer(p.stdout, dtype="<f4").astype(np.float64).copy(), sr


def write_wav(path, x, sr):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak > 0.98:
        x = x * (0.98 / peak)
    pcm = np.clip(x * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return os.path.abspath(path)


def remove_dc(x):
    return x - float(np.mean(x))


def declip(x, threshold=0.97, max_run=64):
    """Replace short clipped runs with linear interpolation between edges."""
    bad = np.abs(x) >= threshold
    if not np.any(bad):
        return x, 0
    out = x.copy()
    fixed = 0
    i = 0
    while i < len(bad):
        if not bad[i]:
            i += 1
            continue
        j = i
        while j < len(bad) and bad[j] and j - i < max_run:
            j += 1
        if j < len(bad) and j - i >= 2:
            left = out[i - 1] if i > 0 else 0.0
            right = out[j] if j < len(out) else 0.0
            out[i:j] = np.linspace(left, right, j - i + 2)[1:-1]
            fixed += j - i
        i = j
    return out, fixed


def denoise(x, sr, noise_slice=None, alpha=1.6, floor=0.08):
    """STFT spectral subtraction with a measured noise profile."""
    frame = 1024
    hop = frame // 2
    if len(x) < frame:
        return x.copy(), 0.0
    win = np.hanning(frame)
    if noise_slice is None:
        env = np.array([float(np.sqrt(np.mean(x[i:i + frame] ** 2)))
                        for i in range(0, len(x) - frame, hop)])
        start = int(np.argmin(env)) * hop if len(env) else 0
        noise_slice = (start, start + frame)
    a, b = noise_slice
    noise_seg = x[a:min(b, len(x))]
    if len(noise_seg) < 64:
        return x.copy(), 0.0
    if len(noise_seg) < frame:
        noise_seg = np.pad(noise_seg, (0, frame - len(noise_seg)))
    noise_seg = noise_seg[:frame]
    # same window/FFT size as analysis frames -> identical bin count
    noise_mag = np.abs(np.fft.rfft(noise_seg * win))

    acc = np.zeros(len(x) + frame)
    norm = np.zeros(len(x) + frame)
    for pos in range(0, len(x) - frame + 1, hop):
        spec = np.fft.rfft(x[pos:pos + frame] * win)
        mag = np.abs(spec)
        clean = np.maximum(mag - alpha * noise_mag, floor * mag)
        rebuilt = np.fft.irfft(clean * np.exp(1j * np.angle(spec)), frame)
        acc[pos:pos + frame] += rebuilt * win
        norm[pos:pos + frame] += win ** 2
    out = np.zeros_like(x)
    valid = norm[:len(x)] > 1e-6
    out[valid] = acc[:len(x)][valid] / norm[:len(x)][valid]
    attenuation = 20 * math.log10(max(float(np.std(out) / max(np.std(x), 1e-9)), 1e-6))
    return out, round(attenuation, 2)


def repair(x, sr, dc=False, declip_it=False, denoise_it=False,
           noise_slice=None, alpha=1.6):
    report = {"samples": len(x), "seconds": round(len(x) / sr, 3)}
    if dc:
        before = float(np.mean(x))
        x = remove_dc(x)
        report["dc_removed"] = round(before, 6)
    if declip_it:
        x, fixed = declip(x)
        report["clipped_samples_fixed"] = fixed
    if denoise_it:
        x, db = denoise(x, sr, noise_slice, alpha)
        report["noise_attenuation_db"] = db
        report["noise_is_estimate"] = True
    report["peak_after"] = round(float(np.max(np.abs(x))), 5) if len(x) else 0.0
    return x, report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--dc", action="store_true")
    ap.add_argument("--declip", action="store_true")
    ap.add_argument("--denoise", action="store_true")
    ap.add_argument("--noise-start", type=float, default=None, help="ms")
    ap.add_argument("--noise-end", type=float, default=None, help="ms")
    ap.add_argument("--alpha", type=float, default=1.6)
    ap.add_argument("--sr", type=int, default=48000)
    a = ap.parse_args(argv)
    x, sr = decode(a.ffmpeg, a.src, a.sr)
    ns = None
    if a.noise_start is not None and a.noise_end is not None:
        ns = (int(a.noise_start / 1000 * sr), int(a.noise_end / 1000 * sr))
    y, rep = repair(x, sr, a.dc, a.declip, a.denoise, ns, a.alpha)
    rep["output"] = write_wav(a.out, y, sr)
    rep["note"] = "steady-noise prototype; verify by listening before delivery"
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
