"""Animate a mono source along a spatial trajectory with Doppler and binaural rendering.

Standard CLI: motion_path.py SRC --out OUT.wav --path flyby|orbit|linear|custom
              [--duration 3] [--bpm-free] [--fps 120] [--room none] [--seed 0]
              [--keys keys.json] [--doppler 1] [--az-from -90] [--az-to 90]
              [--dist-from 6] [--dist-to 6] [--closest 1.5]
Output: JSON on stdout. Deterministic for fixed inputs/seed.
"""
import argparse
import hashlib
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import spatialize as SP  # noqa: E402

SPEED_OF_SOUND = 343.0


def keyframes(kind, duration_s, fps=120, keys=None, az_from=-90.0, az_to=90.0,
              dist_from=6.0, dist_to=6.0, closest=1.5, elevation=0.0):
    """Return (times_s, azimuths, elevations, distances) arrays."""
    n = max(2, int(duration_s * fps) + 1)
    t = np.linspace(0.0, duration_s, n)
    if kind == "flyby":
        # Straight-line pass in front of the listener, constant lateral speed.
        span = max(2.0 * closest, 8.0)
        x = (2.0 * t / max(duration_s, 1e-6) - 1.0) * span / 2.0
        az = np.degrees(np.arctan2(x, closest))
        dist = np.sqrt(x * x + closest * closest)
        el = np.full(n, float(elevation))
    elif kind == "orbit":
        az = -180.0 + 360.0 * t / max(duration_s, 1e-6)
        dist = np.full(n, float(dist_from))
        el = np.full(n, float(elevation))
    elif kind == "linear":
        w = t / max(duration_s, 1e-6)
        az = az_from + (az_to - az_from) * w
        dist = dist_from + (dist_to - dist_from) * w
        el = np.full(n, float(elevation))
    elif kind == "custom":
        if not keys:
            raise ValueError("custom path needs --keys keys.json")
        rows = keys if isinstance(keys, list) else keys.get("keys", [])
        rows = sorted(rows, key=lambda r: float(r.get("t_ms", r.get("t", 0))))
        if len(rows) < 2:
            raise ValueError("custom path needs at least two keyframes")
        # Times are normalised to [0, duration] so ms and seconds both work.
        kt = np.array([float(r.get("t_ms", r.get("t", 0))) for r in rows])
        ka = np.array([float(r.get("azimuth", r.get("az", 0))) for r in rows])
        ke = np.array([float(r.get("elevation", r.get("el", 0))) for r in rows])
        kd = np.array([float(r.get("distance", r.get("dist", 1))) for r in rows])
        kt = np.clip((kt - kt[0]) / max(kt[-1] - kt[0], 1e-9), 0, 1) * duration_s
        az = np.interp(t, kt, ka)
        el = np.interp(t, kt, ke)
        dist = np.interp(t, kt, kd)
    else:
        raise ValueError("unknown path: %s" % kind)
    return t, az, el, np.maximum(dist, 0.2)


def render(sig, sr, t, az, el, dist, room="none", doppler=1.0, seed=0, fps=120):
    """Return (left, right, report) for a mono source on a motion path."""
    sig = np.asarray(sig, dtype=np.float64)
    n_out = int(round(t[-1] * sr))
    if n_out <= 0 or len(sig) == 0:
        raise ValueError("empty input or duration")
    # Radial velocity per keyframe (m/s): positive means receding.
    dt = np.maximum(np.diff(t), 1e-9)
    radial = np.diff(dist) / dt
    radial = np.concatenate([radial[:1], radial])
    factor = 1.0 - doppler * radial / SPEED_OF_SOUND
    factor = np.clip(factor, 0.75, 1.25)
    # Integrate playback rate to obtain a fractional source index per sample.
    tt = np.linspace(t[0], t[-1], n_out)
    f = np.interp(tt, t, factor)
    pos = np.cumsum(f)
    xp = np.arange(len(sig), dtype=np.float64)
    moved = np.interp(pos, xp, sig, left=0.0, right=0.0)

    hop = max(64, int(sr / max(1, fps)))
    left = np.zeros(n_out)
    right = np.zeros(n_out)
    k = 0
    for start in range(0, n_out, hop):
        end = min(start + hop, n_out)
        l, r, _ = SP.render(moved[start:end], sr, float(az[k]),
                            float(el[k]), float(dist[k]), room=room,
                            head_shadow=True, seed=seed)
        left[start:end] = l
        right[start:end] = r
        k = min(k + 1, len(az) - 1)
    report = {
        "samples": n_out,
        "blocks": int(math.ceil(n_out / hop)),
        "azimuth_range": [round(float(np.min(az)), 2), round(float(np.max(az)), 2)],
        "distance_range": [round(float(np.min(dist)), 3), round(float(np.max(dist)), 3)],
        "doppler_factor_range": [round(float(np.min(factor)), 5),
                                 round(float(np.max(factor)), 5)],
        "sample_path": [
            {"ms": round(float(t[i] * 1000), 1),
             "azimuth": round(float(az[i]), 1),
             "distance": round(float(dist[i]), 2),
             "rate": round(float(factor[i]), 5)}
            for i in np.linspace(0, len(t) - 1, min(12, len(t))).astype(int)
        ],
        "room": room, "seed": seed,
    }
    return left, right, report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("src")
    ap.add_argument("--out", required=True)
    ap.add_argument("--path", default="flyby",
                    choices=("flyby", "orbit", "linear", "custom"))
    ap.add_argument("--duration", type=float, default=3.0)
    ap.add_argument("--fps", type=int, default=120)
    ap.add_argument("--room", default="none", choices=tuple(SP.ROOMS))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--doppler", type=float, default=1.0)
    ap.add_argument("--keys", help="JSON keyframes for --path custom")
    ap.add_argument("--az-from", type=float, default=-90.0)
    ap.add_argument("--az-to", type=float, default=90.0)
    ap.add_argument("--dist-from", type=float, default=6.0)
    ap.add_argument("--dist-to", type=float, default=6.0)
    ap.add_argument("--closest", type=float, default=1.5)
    ap.add_argument("--elevation", type=float, default=0.0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    keys = None
    if a.keys:
        with open(a.keys, encoding="utf-8") as fh:
            keys = json.load(fh)
    sig, sr = SP.decode(a.ffmpeg, a.src, 48000)
    t, az, el, dist = keyframes(a.path, a.duration, a.fps, keys, a.az_from,
                                a.az_to, a.dist_from, a.dist_to, a.closest,
                                a.elevation)
    left, right, rep = render(sig, sr, t, az, el, dist, a.room, a.doppler,
                              a.seed, a.fps)
    out = SP.write_stereo(a.out, left, right, sr)
    rep["path_sha256"] = hashlib.sha256(json.dumps(
        {"t": t.tolist(), "az": az.tolist(), "el": el.tolist(),
         "dist": dist.tolist(), "doppler": a.doppler, "seed": a.seed,
         "room": a.room}, sort_keys=True).encode()).hexdigest()[:16]
    rep["output"] = out
    rep["ok"] = True
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
