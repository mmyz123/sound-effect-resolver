#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Minimise a sound pack's byte size under loudness and quality constraints.

Export profiles answer "how do I export for Unity?". This answers the reverse
question: "what is the smallest encoding that still sounds like this and hits
my loudness target?" For every source it searches codec / bitrate / sample
rate combinations, measures the real encoded size, and scores perceptual
drift with a Bark-band spectral distance. Only candidates inside the drift
budget are eligible; the cheapest survivor wins.

  python scripts/size_optimizer.py candidates
  python scripts/size_optimizer.py optimise --dir specs_output --target-lufs -18 --out ./mobile
  python scripts/size_optimizer.py report result.json --top 5

ffmpeg + numpy + stdlib only.
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import inspect_audio as IA  # noqa: E402
import accessibility as AC  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a")


def candidates():
    """Encoding candidates ordered roughly from smallest to largest."""
    return [
        {"name": "mp3_q9_22k", "ext": "mp3", "args": ["-ac", "1", "-ar", "22050", "-c:a", "libmp3lame", "-q:a", "9"]},
        {"name": "aac_32k_32k", "ext": "m4a", "args": ["-ac", "1", "-ar", "32000", "-c:a", "aac", "-b:a", "32k"]},
        {"name": "ogg_q1_44k", "ext": "ogg", "args": ["-ac", "1", "-ar", "44100", "-c:a", "libvorbis", "-q:a", "1"]},
        {"name": "mp3_q6_44k", "ext": "mp3", "args": ["-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-q:a", "6"]},
        {"name": "aac_64k_44k", "ext": "m4a", "args": ["-ac", "1", "-ar", "44100", "-c:a", "aac", "-b:a", "64k"]},
        {"name": "ogg_q3_48k", "ext": "ogg", "args": ["-ac", "1", "-ar", "48000", "-c:a", "libvorbis", "-q:a", "3"]},
        {"name": "mp3_q4_44k", "ext": "mp3", "args": ["-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-q:a", "4"]},
        {"name": "wav16_22k", "ext": "wav", "args": ["-ac", "1", "-ar", "22050", "-c:a", "pcm_s16le"]},
        {"name": "wav16_44k", "ext": "wav", "args": ["-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le"]},
        {"name": "wav24_48k", "ext": "wav", "args": ["-ac", "1", "-ar", "48000", "-c:a", "pcm_s24le"]},
    ]


def _spectral_distance(ffmpeg, a, b):
    """Bark-band log-energy RMSE between source and encoded copy (0..1)."""
    xa, sr_a = IA.decode(ffmpeg, a, 48000)
    xb, sr_b = IA.decode(ffmpeg, b, 48000)
    ea = AC._band_energy(xa, sr_a, normalize=True)
    eb = AC._band_energy(xb, sr_b, normalize=True)
    la, lb = np.log(ea + 1e-6), np.log(eb + 1e-6)
    diff = la - lb
    return float(min(1.0, math.sqrt(float(np.mean(diff ** 2))) / 3.0))


def _source_lufs(ffmpeg, path):
    try:
        import audio_post as AP
        m = AP.measure_loudness_full(ffmpeg, path)
        i = m.get("input_i")
        if i is not None and math.isfinite(float(i)):
            return float(i)
        s = AP.measure_short_lufs(ffmpeg, path)
        return float(s) if s is not None and math.isfinite(float(s)) else None
    except Exception:
        return None


def _collect(files, dirs):
    out = []
    for f in files or []:
        if os.path.isfile(f):
            out.append(f)
    for d in dirs or []:
        for root, _sub, names in os.walk(d):
            for fn in sorted(names):
                if fn.lower().endswith(AUDIO_EXT):
                    out.append(os.path.join(root, fn))
    return sorted(set(out))


def optimise(ffmpeg, files, out_dir, target_lufs=None, max_dist=0.22,
             dirs=None, max_candidates=None):
    """Pick the smallest acceptable encoding for each source clip."""
    sources = _collect(files, dirs)
    if not sources:
        return {"ok": False, "error": "no input audio"}
    cands = candidates()
    if max_candidates:
        cands = cands[:int(max_candidates)]
    os.makedirs(out_dir, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="sfx_size_")
    rows, total_before, total_after = [], 0, 0
    try:
        for src in sources:
            size_before = os.path.getsize(src)
            total_before += size_before
            lufs = _source_lufs(ffmpeg, src) if target_lufs is not None else None
            af = []
            gain = None
            if target_lufs is not None and lufs is not None:
                gain = round(float(target_lufs) - lufs, 2)
                af = ["-af", "volume=%.2fdB" % gain]
            trials = []
            for c in cands:
                dst = os.path.join(tmp, c["name"] + "." + c["ext"])
                cmd = [ffmpeg, "-y", "-v", "error", "-i", src] + af + \
                      c["args"] + [dst]
                r = subprocess.run(cmd, capture_output=True)
                if r.returncode != 0 or not os.path.isfile(dst):
                    trials.append({"candidate": c["name"], "ok": False,
                                   "error": "encode failed"})
                    continue
                dist = _spectral_distance(ffmpeg, src, dst)
                trials.append({"candidate": c["name"], "ok": True,
                               "bytes": os.path.getsize(dst),
                               "spectral_distance": round(dist, 4),
                               "acceptable": dist <= max_dist})
            eligible = [t for t in trials if t.get("ok") and t["acceptable"]]
            if eligible:
                best = min(eligible, key=lambda t: t["bytes"])
                chosen = next(c for c in cands if c["name"] == best["candidate"])
                final = os.path.join(out_dir, os.path.basename(src))
                stem, _ext = os.path.splitext(final)
                final = stem + "." + chosen["ext"]
                shutil.copyfile(os.path.join(tmp, best["candidate"] + "." + chosen["ext"]),
                                final)
                total_after += best["bytes"]
                rows.append({"file": src, "chosen": chosen["name"],
                             "output": final, "bytes_before": size_before,
                             "bytes_after": best["bytes"],
                             "saved_bytes": size_before - best["bytes"],
                             "source_lufs": round(lufs, 2) if lufs is not None else None,
                             "gain_db": gain,
                             "spectral_distance": best["spectral_distance"]})
            else:
                shutil.copyfile(src, os.path.join(out_dir, os.path.basename(src)))
                total_after += size_before
                rows.append({"file": src, "chosen": "copy_original",
                             "output": os.path.join(out_dir, os.path.basename(src)),
                             "bytes_before": size_before, "bytes_after": size_before,
                             "saved_bytes": 0, "reason": "no candidate within drift budget"})
            rows[-1]["trials"] = trials
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    saved = total_before - total_after
    return {"ok": True, "clips": len(rows), "candidates": len(cands),
            "target_lufs": target_lufs, "max_spectral_distance": max_dist,
            "bytes_before": total_before, "bytes_after": total_after,
            "saved_bytes": saved,
            "saved_percent": round(100.0 * saved / max(1, total_before), 2),
            "rows": rows,
            "note": "spectral distance is a proxy, not listening test; verify critical cues"}


def report(result, top=5):
    if isinstance(result, str):
        with open(result, encoding="utf-8") as fh:
            result = json.load(fh)
    picks = sorted(result.get("rows", []), key=lambda r: -r.get("saved_bytes", 0))
    return {"ok": True, "bytes_before": result.get("bytes_before"),
            "bytes_after": result.get("bytes_after"),
            "saved_percent": result.get("saved_percent"),
            "top_savings": [{"file": r.get("file"), "chosen": r.get("chosen"),
                             "saved_bytes": r.get("saved_bytes")} for r in picks[:top]],
            "fallback_count": sum(1 for r in result.get("rows", [])
                                  if r.get("chosen") == "copy_original")}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("candidates", help="list encoding candidates")
    p = sub.add_parser("optimise", help="search for the smallest acceptable encoding")
    p.add_argument("files", nargs="*")
    p.add_argument("--dir", action="append", dest="dirs")
    p.add_argument("--out", required=True)
    p.add_argument("--target-lufs", type=float)
    p.add_argument("--max-dist", type=float, default=0.22)
    p.add_argument("--max-candidates", type=int)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("report", help="summarise an optimisation result")
    p.add_argument("result")
    p.add_argument("--top", type=int, default=5)
    a = ap.parse_args(argv)
    if a.cmd == "candidates":
        out = {"ok": True, "count": len(candidates()), "candidates": candidates()}
    elif a.cmd == "optimise":
        out = optimise(a.ffmpeg, a.files, a.out, a.target_lufs, a.max_dist,
                       a.dirs, a.max_candidates)
        with open(os.path.join(a.out, "size_report.json"), "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    elif a.cmd == "report":
        out = report(a.result, a.top)
    else:
        ap.print_help()
        return 0
    brief = {k: v for k, v in out.items() if k != "rows"}
    print(json.dumps(brief, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
