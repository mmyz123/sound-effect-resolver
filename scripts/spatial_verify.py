#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Verify where a binaural render actually places a sound.

`spatialize` and `hrtf` report the requested azimuth; this measures the
rendered stereo file and estimates the azimuth back from interaural time
difference, cross-checking with interaural level difference. It catches a
silent channel swap, a lost delay, or a renderer that reports the wrong
angle. Front/back cannot be resolved from ITD alone and is flagged.

  python scripts/spatial_verify.py verify binaural.wav --target -60
  python scripts/spatial_verify.py sweep mono.wav --angles -90 -60 -30 0 30 60 90

ffmpeg + numpy + stdlib only.
"""

import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import spatialize as SP  # noqa: E402

SR = 48000
MAX_LAG_MS = 2.0


def decode_stereo(ffmpeg, path, sr=SR):
    import subprocess
    cmd = [ffmpeg, "-v", "error", "-i", path, "-ac", "2", "-ar", str(sr),
           "-f", "f32le", "-"]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0 or len(p.stdout) < 8:
        raise RuntimeError("stereo decode failed: %s" %
                           p.stderr.decode("utf-8", "replace")[-300:])
    x = np.frombuffer(p.stdout, dtype="<f4").astype(np.float64)
    return x.reshape(-1, 2)[:, 0], x.reshape(-1, 2)[:, 1], sr


def measure(ffmpeg, path):
    """Estimate ITD/ILD/azimuth from a binaural clip."""
    left, right, sr = decode_stereo(ffmpeg, path)
    n = min(len(left), len(right))
    left, right = left[:n], right[:n]
    maxlag = int(sr * MAX_LAG_MS / 1000.0)
    # Shift a FIXED analysis window. Truncating the window at each lag biases
    # the peak toward zero for decaying transients (a click's loudest part is
    # at the front), which compressed ±90 deg down to about ±55 deg.
    step = max(1, n // 24000)
    lw, rw = left[::step], right[::step]
    lw = lw - lw.mean(); rw = rw - rw.mean()
    ln = np.linalg.norm(lw); rn = np.linalg.norm(rw)
    if ln < 1e-9 or rn < 1e-9:
        return {"ok": False, "error": "silent channel"}
    raw_l, raw_r = lw.copy(), rw.copy()
    lw, rw = lw / ln, rw / rn
    # GCC-PHAT: phase whitening keeps the delay estimate usable even when the
    # far ear is heavily low-passed by head shadow (plain cross-correlation
    # locks onto the long low-frequency wavelength and collapses near ±60°).
    maxlag = max(1, int(sr * MAX_LAG_MS / 1000.0 / step))
    nfft = 1 << (2 * len(lw)).bit_length()
    lf = np.fft.rfft(lw, nfft)
    rf = np.fft.rfft(rw, nfft)
    cross = lf * np.conj(rf)
    cross /= np.maximum(np.abs(cross), 1e-12)
    cc = np.fft.irfft(cross, nfft)
    lags = np.arange(-maxlag, maxlag + 1)
    lag = int(lags[int(np.argmax(cc[lags % nfft]))])
    itd_ms = lag * step / float(sr) * 1000.0
    ratio = itd_ms / SP.MAX_ITD_MS
    az = math.degrees(math.asin(max(-1.0, min(1.0, ratio)))) if abs(ratio) <= 1.0 \
         else math.copysign(90.0, ratio)
    lr = float(np.sqrt(np.mean(left ** 2)))
    rr = float(np.sqrt(np.mean(right ** 2)))
    ild = 20.0 * math.log10(max(lr, 1e-9) / max(rr, 1e-9))
    # Correlation on the ORIGINAL waveforms, aligned by the measured delay.
    # Phase-whitened GCC arrays are deliberately decorrelated, so using them
    # here falsely flags every off-centre render as "low correlation".
    shift = int(round(lag))
    if shift > 0:
        a2, b2 = raw_l[shift:], raw_r[:len(raw_r) - shift]
    elif shift < 0:
        a2, b2 = raw_l[:len(raw_l) + shift], raw_r[-shift:]
    else:
        a2, b2 = raw_l, raw_r
    corr = float(np.dot(a2, b2) /
                 max(1e-12, np.linalg.norm(a2) * np.linalg.norm(b2)))
    return {"ok": True, "path": os.path.abspath(path),
            "itd_ms": round(itd_ms, 4), "estimated_azimuth_deg": round(az, 2),
            "ild_db": round(ild, 2), "interaural_correlation": round(corr, 4),
            "channel_rms_db": [round(20 * math.log10(max(lr, 1e-9)), 2),
                               round(20 * math.log10(max(rr, 1e-9)), 2)],
            "note": "ITD-only azimuth; front/back ambiguity is not resolved"}


def verify(ffmpeg, path, target_az, tolerance=15.0):
    m = measure(ffmpeg, path)
    if not m.get("ok"):
        return m
    err = abs(m["estimated_azimuth_deg"] - float(target_az))
    issues = []
    if err > tolerance:
        issues.append("azimuth off by %.1f deg" % err)
    if m["interaural_correlation"] < 0.2:
        issues.append("low interaural correlation — may be mono or decorrelated")
    if abs(target_az) > 5 and abs(m["itd_ms"]) < 0.02:
        issues.append("no measurable ITD — delay may have been lost")
    return {**m, "target_azimuth_deg": float(target_az),
            "error_deg": round(err, 2), "tolerance_deg": tolerance,
            "issues": issues,
            "verdict": "OK" if not issues else "MISMATCH"}


def sweep(ffmpeg, mono, angles, out_dir=None):
    """Render known angles with the project spatializer and verify each."""
    sig, sr = SP.decode(ffmpeg, mono)
    tmp = out_dir or os.path.join(os.path.dirname(os.path.abspath(mono)), "_spverify")
    os.makedirs(tmp, exist_ok=True)
    rows = []
    for az in angles:
        left, right, _par = SP.render(sig, sr, float(az))
        path = os.path.join(tmp, "az_%d.wav" % int(az))
        SP.write_stereo(path, left, right, sr)
        rows.append(verify(ffmpeg, path, az))
    if not out_dir:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    ok = [r for r in rows if r.get("verdict") == "OK"]
    errors = [r.get("error_deg", 999) for r in rows]
    return {"ok": True, "source": os.path.abspath(mono), "tested": len(rows),
            "passed": len(ok), "max_error_deg": round(max(errors), 2) if errors else 0,
            "mean_error_deg": round(float(np.mean(errors)), 2) if errors else 0,
            "rows": rows,
            "note": "self-check of the project renderer, not a measured HRTF"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("verify", help="verify one binaural file")
    p.add_argument("file")
    p.add_argument("--target", type=float, required=True)
    p.add_argument("--tolerance", type=float, default=15.0)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("measure", help="estimate azimuth without a target")
    p.add_argument("file")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("sweep", help="render+verify known angles")
    p.add_argument("mono")
    p.add_argument("--angles", nargs="+", type=float,
                   default=[-90, -60, -30, 0, 30, 60, 90])
    p.add_argument("--out")
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "verify":
        out = verify(a.ffmpeg, a.file, a.target, a.tolerance)
    elif a.cmd == "measure":
        out = measure(a.ffmpeg, a.file)
    elif a.cmd == "sweep":
        out = sweep(a.ffmpeg, a.mono, a.angles, a.out)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
