"""Objective A/B comparison with named differences and concrete fix commands.

Standard CLI: ab_metrics.py A.wav|B_DIR B.wav|B_DIR [--tol 1.0] [--ffmpeg ffmpeg]
Output: JSON on stdout. A is the reference; all deltas are B minus A.
"""
import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import inspect_audio as IA  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aif", ".aiff")
KEYS = ("duration_ms", "peak_dbfs", "rms_dbfs", "crest_factor_db",
        "dc_offset", "spectral_centroid_hz", "spectral_flatness",
        "lufs", "true_peak_dbtp")


def collect(path, ffmpeg):
    if os.path.isdir(path):
        files = sorted(os.path.join(path, n) for n in os.listdir(path)
                       if n.lower().endswith(AUDIO_EXT))
    else:
        files = [path]
    if not files:
        raise ValueError("no audio files in %s" % path)
    rows = []
    for p in files:
        f = IA.analyze(p, ffmpeg)
        f["quality"] = IA.quality_score(f)
        rows.append(f)
    return rows


def aggregate(rows):
    out = {"files": len(rows), "primary": os.path.basename(rows[0]["file"])}
    for k in KEYS + ("quality",):
        vals = [r.get(k) for r in rows if isinstance(r.get(k), (int, float))]
        out[k] = round(statistics.mean(vals), 3) if vals else None
    out["flags"] = sorted({flag for r in rows for flag in r.get("flags", [])})
    return out


def compare(a, b, tol=1.0):
    deltas = {}
    for k in KEYS + ("quality",):
        av, bv = a.get(k), b.get(k)
        deltas[k] = round(bv - av, 3) if (isinstance(av, (int, float))
                                        and isinstance(bv, (int, float))) else None
    try:
        res = IA.compare_features(a, b)
        sim, diff = res if isinstance(res, tuple) and len(res) == 2 else (
            res.get("similarity"), res.get("diff", {}))
    except Exception:  # noqa: BLE001
        sim, diff = None, {}
    notes, fixes = [], []
    dl = deltas.get("lufs")
    if dl is not None and abs(dl) > tol:
        direction = "louder" if dl > 0 else "quieter"
        notes.append("B is %.1f dB %s than A (integrated loudness)" %
                     (abs(dl), direction))
        fixes.append({"priority": "high", "reason": "loudness mismatch",
                      "command": "audio_post.py normalize B --out <fixed.wav> --lufs %s"
                                 % a.get("lufs")})
    dc = deltas.get("spectral_centroid_hz")
    if dc is not None and abs(dc) > 500:
        notes.append("B is %s by %.0f Hz centroid" %
                     ("brighter" if dc > 0 else "darker", abs(dc)))
        fixes.append({"priority": "medium", "reason": "spectral tilt",
                      "command": "alter_audio.py B --out <fixed.wav> %s --amount 0.5"
                                 % ("--darker" if dc > 0 else "--brighter")})
    cr = deltas.get("crest_factor_db")
    if cr is not None and cr < -3:
        notes.append("B has %.1f dB less crest (more compressed)" % abs(cr))
        fixes.append({"priority": "medium", "reason": "low dynamics",
                      "command": "alter_audio.py B --out <fixed.wav> --punchy --amount 0.5"})
    dd = deltas.get("duration_ms")
    if dd is not None and abs(dd) > 50:
        notes.append("B differs in length by %.0f ms" % abs(dd))
        fixes.append({"priority": "medium", "reason": "duration mismatch",
                      "command": "alter_audio.py B --out <fixed.wav> %s --amount 0.5"
                                 % ("--shorter" if dd > 0 else "--longer")})
    if "DC_OFFSET" in b.get("flags", []) and "DC_OFFSET" not in a.get("flags", []):
        fixes.append({"priority": "high", "reason": "DC in B",
                      "command": "audio_repair.py B --out <fixed.wav> --dc"})
    if "CLIPPING" in b.get("flags", []) and "CLIPPING" not in a.get("flags", []):
        fixes.append({"priority": "high", "reason": "clipping in B",
                      "command": "audio_repair.py B --out <fixed.wav> --declip"})
    if not fixes:
        notes.append("No material objective difference above tolerance")
    verdict = "DIFFERENT" if any(f["priority"] == "high" for f in fixes) else (
        "MINOR" if fixes else "MATCH")
    return {"ok": True, "verdict": verdict, "similarity": sim,
            "builtin_diff": diff, "deltas": deltas,
            "a_flags": a.get("flags", []), "b_flags": b.get("flags", []),
            "notes": notes, "fixes": fixes,
            "note": "objective metrics only; not a substitute for listening"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--tol", type=float, default=1.0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)
    a = aggregate(collect(args.a, args.ffmpeg))
    b = aggregate(collect(args.b, args.ffmpeg))
    rep = compare(a, b, args.tol)
    rep.update({"a": a, "b": b, "reference": args.a, "subject": args.b})
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
