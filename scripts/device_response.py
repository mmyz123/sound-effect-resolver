#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check what survives a playback device's frequency response.

A cue can pass every QC check in the studio and disappear on a phone speaker.
This applies simplified loudspeaker/headphone responses in the frequency
domain and reports which Bark bands survive, then renders the result for
listening. Responses are approximate transfer curves, not measurements.

  python scripts/device_response.py devices
  python scripts/device_response.py audit a.wav b.wav --device phone_speaker
  python scripts/device_response.py simulate a.wav heard.wav --device tv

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
import accessibility as AC  # noqa: E402

NFFT = 2048
HOP = 1024


def devices():
    return {
        "phone_speaker": "HP 350 Hz, LP 8 kHz, +5 dB presence at 3 kHz",
        "laptop_speaker": "HP 220 Hz, LP 11 kHz, slight hollow 1 kHz",
        "tv_speaker": "HP 140 Hz, LP 6 kHz",
        "headphones": "near-flat 20 Hz-20 kHz",
        "earbuds": "HP 100 Hz, LP 16 kHz, +4 dB air",
        "bluetooth_speaker": "HP 300 Hz, LP 5 kHz, mid emphasis",
    }


def _curve(sr, device):
    f = np.fft.rfftfreq(NFFT, 1.0 / float(sr))
    db = np.zeros_like(f)
    if device not in devices():
        raise ValueError("unknown device: %s" % device)
    if device == "phone_speaker":
        db[f < 350] = -30.0 * (350.0 / np.maximum(f[f < 350], 20.0))
        db[f > 8000] = -18.0 * np.log2(f[f > 8000] / 8000.0)
        db += 5.0 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 3000.0) / 0.6) ** 2)
    elif device == "laptop_speaker":
        db[f < 220] = -26.0 * (220.0 / np.maximum(f[f < 220], 20.0))
        db[f > 11000] = -12.0 * np.log2(f[f > 11000] / 11000.0)
        db -= 3.0 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 1000.0) / 0.4) ** 2)
    elif device == "tv_speaker":
        db[f < 140] = -24.0 * (140.0 / np.maximum(f[f < 140], 20.0))
        db[f > 6000] = -20.0 * np.log2(f[f > 6000] / 6000.0)
    elif device == "earbuds":
        db[f < 100] = -28.0 * (100.0 / np.maximum(f[f < 100], 20.0))
        db[f > 16000] = -6.0 * np.log2(f[f > 16000] / 16000.0)
        db[f > 6000] += 4.0
    elif device == "bluetooth_speaker":
        db[f < 300] = -28.0 * (300.0 / np.maximum(f[f < 300], 20.0))
        db[f > 5000] = -22.0 * np.log2(f[f > 5000] / 5000.0)
        db += 3.0 * np.exp(-0.5 * (np.log2(np.maximum(f, 1) / 1500.0) / 0.8) ** 2)
    return 10.0 ** (np.clip(db, -60.0, 12.0) / 20.0)


def _ola(x, gains):
    x = np.asarray(x, dtype=np.float64)
    win = np.hanning(NFFT)
    out = np.zeros_like(x)
    norm = np.zeros_like(x)
    for i in range(0, len(x), HOP):
        seg = x[i:i + NFFT]
        if len(seg) < NFFT:
            seg = np.pad(seg, (0, NFFT - len(seg)))
        y = np.fft.irfft(np.fft.rfft(seg * win) * gains, NFFT)
        n = min(NFFT, len(x) - i)
        out[i:i + n] += y[:n] * win[:n]
        norm[i:i + n] += win[:n] ** 2
    return out / np.maximum(norm, 1e-9)


def apply(ffmpeg, src, dst, device="phone_speaker"):
    if device not in devices():
        return {"ok": False, "error": "unknown device", "available": sorted(devices())}
    sig, sr = IA.decode(ffmpeg, src, 48000)
    y = _ola(sig, _curve(sr, device))
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    if peak > 0:
        y = y * min(1.0, 0.95 / peak)
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    with wave.open(dst, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(np.clip(y * 32767.0, -32768, 32767).astype("<i2").tobytes())
    return {"ok": True, "device": device, "path": os.path.abspath(dst),
            "samples": len(y), "bytes": os.path.getsize(dst)}


def audit(ffmpeg, files, device="phone_speaker"):
    if device not in devices():
        return {"ok": False, "error": "unknown device", "available": sorted(devices())}
    rows = []
    for path in files:
        sig, sr = IA.decode(ffmpeg, path, 48000)
        base = AC._band_energy(sig, sr, normalize=False)
        heard = AC._band_energy(_ola(sig, _curve(sr, device)), sr, normalize=False)
        ratio = heard / np.maximum(base, 1e-9)
        edges = np.asarray(AC.EDGES[:-1])
        hf, lf = edges >= 2000, edges < 500
        # Geometric mean over bands: a single loud band must not hide the
        # fact that the rest of the region was filtered out.
        def _geo(sel):
            v = np.clip(ratio[sel], 1e-4, 1.0)
            return float(np.clip(np.exp(np.mean(np.log(v))), 0.0, 1.0))
        hf_keep, lf_keep = _geo(hf), _geo(lf)
        keep = 0.35 * hf_keep + 0.65 * lf_keep
        lost = ["%d-%d" % (AC.EDGES[i], AC.EDGES[i + 1])
                for i in range(len(ratio)) if ratio[i] < 0.25]
        risk = "OK" if keep >= 0.7 else "DEGRADED" if keep >= 0.35 else "INAUDIBLE"
        advice = []
        if lost:
            advice.append("add a duplicate cue below %s Hz" % lost[0].split("-")[0])
        if keep < 0.35:
            advice.append("this cue will not read on %s" % device)
        rows.append({"file": os.path.abspath(path), "device": device,
                     "high_band_retention": round(keep, 3), "risk": risk,
                     "lost_bands": lost, "advice": advice})
    worst = sorted(rows, key=lambda r: r["high_band_retention"])[:3]
    return {"ok": True, "device": device, "response": devices()[device],
            "clips": len(rows), "rows": rows,
            "worst": [r["file"] for r in worst],
            "note": "simplified transfer curve; verify on real hardware"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("devices", help="list playback responses")
    p = sub.add_parser("audit", help="band survival on a device")
    p.add_argument("files", nargs="+")
    p.add_argument("--device", default="phone_speaker", choices=sorted(devices()))
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("simulate", help="render the device-filtered audio")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--device", default="phone_speaker", choices=sorted(devices()))
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "devices":
        out = {"ok": True, "count": len(devices()), "devices": devices()}
    elif a.cmd == "audit":
        out = audit(a.ffmpeg, a.files, a.device)
    elif a.cmd == "simulate":
        out = apply(a.ffmpeg, a.src, a.dst, a.device)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
