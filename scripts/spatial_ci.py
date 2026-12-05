#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Confidence intervals and multi-distance checks for spatial verification.

spatial_verify measures one azimuth at a time. This wraps repeated sweeps and
reports mean ± confidence interval per target angle, plus a multi-distance
series where ITD should stay constant and ILD should grow with distance. All
numbers come from actual rendered audio via GCC-PHAT — nothing is asserted
from the render parameters.

  python scripts/spatial_ci.py sweep --file spatial.wav --azimuths -60,-30,0,30,60 --repeats 5
  python scripts/spatial_ci.py distance --azimuth 40 --distances 1,2,4 --out ci.json

ffmpeg + numpy. Advisory: uses the analytic renderer, not a measured HRIR.
"""

import argparse
import json
import math
import os
import sys

import numpy as np  # noqa: E402

try:
    import spatial_verify as SV  # noqa: E402
    import spatialize as SP  # noqa: E402
    import inspect_audio as IA  # noqa: E402
except ImportError:  # pragma: no cover
    SV = SP = IA = None


def _mean_ci(values, conf=0.95):
    a = np.asarray(values, float)
    n = len(a)
    if n == 0:
        return {"mean": 0.0, "lo": 0.0, "hi": 0.0, "n": 0}
    mean = float(a.mean())
    sd = float(a.std(ddof=1)) if n > 1 else 0.0
    # t approximation via normal quantile; documented as approximate.
    z = 1.96 if conf >= 0.95 else 1.645
    half = z * sd / math.sqrt(n)
    return {"mean": round(mean, 4), "lo": round(mean - half, 4),
            "hi": round(mean + half, 4), "n": n}


def sweep(ffmpeg, path, azimuths, repeats=5):
    rows = []
    for az in azimuths:
        vals, errs = [], []
        for _ in range(max(1, repeats)):
            v = SV.verify(ffmpeg, path, az)
            if not v.get("ok"):
                continue
            vals.append(float(v.get("error_deg", 0.0)))
            errs.append(float(v.get("itd_ms", 0.0)))
        ci = _mean_ci(vals)
        rows.append({"azimuth_deg": az, "error_deg": ci,
                     "itd_ms": _mean_ci(errs),
                     "pass": ci["hi"] <= 12.0 and ci["n"] > 0})
    passed = sum(1 for r in rows if r["pass"])
    return {"ok": True, "file": os.path.abspath(path), "repeats": repeats,
            "tested": len(rows), "passed": passed, "rows": rows,
            "verdict": "PASS" if passed == len(rows) else "FAIL",
            "advisory": "analytic HRTF; measured HRIR not loaded"}


def distance_series(ffmpeg, src, azimuth=40.0, distances=(1.0, 2.0, 4.0)):
    sig, sr = IA.decode(ffmpeg, src, 48000)
    sig = np.asarray(sig, float)
    tmp_rows = []
    import tempfile
    work = tempfile.mkdtemp(prefix="sfx_spatial_ci_")
    for dist in distances:
        l, r, _ = SP.render(sig, sr, azimuth, distance=dist)
        p = os.path.join(work, "d%s.wav" % str(dist).replace(".", "_"))
        SP.write_stereo(p, l, r, sr)
        m = SV.measure(ffmpeg, p)
        lr = float(np.sqrt(np.mean(l ** 2)))
        rr = float(np.sqrt(np.mean(r ** 2)))
        ild = 20.0 * math.log10(max(lr, 1e-9) / max(rr, 1e-9))
        tmp_rows.append({"distance": dist,
                         "itd_ms": round(float(m.get("itd_ms", 0.0)), 4),
                         "ild_db": round(ild, 3),
                         "estimated_azimuth": round(float(
                             m.get("estimated_azimuth_deg", 0.0)), 2)})
    itds = [r["itd_ms"] for r in tmp_rows]
    stable = (max(itds) - min(itds)) <= 0.05
    ilds = [abs(r["ild_db"]) for r in tmp_rows]
    monotonic = all(ilds[i] <= ilds[i + 1] + 0.5
                    for i in range(len(ilds) - 1))
    return {"ok": True, "azimuth_deg": azimuth, "rows": tmp_rows,
            "itd_stable": stable, "ild_grows_with_distance": monotonic,
            "verdict": "PASS" if stable and monotonic else "REVIEW",
            "advisory": "distance cues are analytic approximations"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("sweep")
    s.add_argument("--file", required=True)
    s.add_argument("--azimuths", default="-60,-30,0,30,60")
    s.add_argument("--repeats", type=int, default=5)
    s.add_argument("--ffmpeg", default="ffmpeg")
    d = sub.add_parser("distance")
    d.add_argument("--src", required=True)
    d.add_argument("--azimuth", type=float, default=40.0)
    d.add_argument("--distances", default="1,2,4")
    d.add_argument("--ffmpeg", default="ffmpeg")
    for p in (s, d):
        p.add_argument("--out")
    args = ap.parse_args(argv)
    if args.cmd == "sweep":
        azs = [float(x) for x in args.azimuths.split(",") if x.strip()]
        rep = sweep(args.ffmpeg, args.file, azs, args.repeats)
    elif args.cmd == "distance":
        ds = [float(x) for x in args.distances.split(",") if x.strip()]
        rep = distance_series(args.ffmpeg, args.src, args.azimuth, ds)
    else:
        ap.print_help()
        return 2
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
