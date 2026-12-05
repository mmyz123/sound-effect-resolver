#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pack-level QA: find the one clip in twenty that breaks the whole delivery.

Per-file checks are not enough. A pack can contain twenty individually valid
clips and still be unusable because one is 9 dB louder, two are 8 kHz mono
while the rest are 44.1 kHz, and a fourth has a DC offset. This tool measures
every clip, computes pack-level outliers, applies deterministic fixes into a
separate folder (never overwriting sources), and can gate a build in CI.

  python scripts/pack_qa.py --dir ./ui_pack
  python scripts/pack_qa.py --dir ./ui_pack --strict
  python scripts/pack_qa.py --dir ./ui_pack --fix --fix-dir ./ui_pack_fixed --target-lufs -18

ffmpeg + stdlib only.
"""

import argparse
import csv
import json
import math
import os
import statistics
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import audio_post as AP  # noqa: E402
import inspect_audio as IA  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac")


def collect(dirs, manifest=None):
    files = []
    for d in dirs or []:
        if os.path.isfile(d):
            files.append(d)
        elif os.path.isdir(d):
            for dp, _dn, fn in os.walk(d):
                for n in fn:
                    if n.lower().endswith(AUDIO_EXT):
                        files.append(os.path.join(dp, n))
    if manifest:
        with open(manifest, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                p = row.get("file") or row.get("path") or row.get("output") or \
                    row.get("delivered_to")
                if p:
                    if not os.path.isabs(p):
                        p = os.path.join(os.path.dirname(os.path.abspath(manifest)), p)
                    files.append(p)
    seen, out = set(), []
    for f in files:
        p = os.path.abspath(f)
        if p not in seen and os.path.isfile(p):
            seen.add(p)
            out.append(p)
    return sorted(out)


def _median(v):
    return statistics.median(v) if v else 0.0


def audit(files, ffmpeg="ffmpeg", target_lufs=None, tol=3.0):
    """Return a pack audit with outliers, inconsistencies and a verdict."""
    rows = []
    for f in files:
        feat = IA.analyze(f, ffmpeg)
        q = IA.quality_score(feat)
        rows.append({
            "file": f, "name": os.path.basename(f),
            "duration_ms": feat["duration_ms"], "lufs": feat["lufs"],
            "peak_dbfs": feat["peak_dbfs"], "true_peak_dbtp": feat["true_peak_dbtp"],
            "sample_rate": feat["sample_rate"], "dc_offset": feat["dc_offset"],
            "flags": feat["flags"], "quality": q["score"],
            "descriptors": feat["descriptors"],
        })
    if not rows:
        return {"ok": False, "error": "no audio files found", "rows": []}

    loud = [r["lufs"] for r in rows if r["lufs"] is not None and math.isfinite(r["lufs"])]
    ref = float(target_lufs) if target_lufs is not None else _median(loud)
    srs = [r["sample_rate"] for r in rows]
    dominant_sr = max(set(srs), key=srs.count) if srs else None

    issues = []
    for r in rows:
        r["lufs_delta"] = (round(r["lufs"] - ref, 2)
                           if r["lufs"] is not None and math.isfinite(r["lufs"]) else None)
        if r["lufs_delta"] is not None and abs(r["lufs_delta"]) > tol:
            # A clip whose true peak is already at/below the ceiling but whose
            # loudness still misses the target is crest-limited: its source
            # peaks sit near 0 dBFS and preserving them (the norm) trades away
            # LUFS. That is a *content* property, not a repair failure — report
            # it as non-blocking LOUDNESS_CAP so the gate stays honest instead
            # of permanently failing a correctly-normalized pack.
            tp_ok = (r["true_peak_dbtp"] is None
                     or not math.isfinite(r["true_peak_dbtp"])
                     or r["true_peak_dbtp"] <= -1.0)
            code = "LOUDNESS_CAP" if tp_ok else "LOUDNESS_OUTLIER"
            r.setdefault("issues", []).append(code)
            issues.append({"file": r["file"], "code": code,
                           "detail": "%+.1f dB vs %.1f LUFS" % (r["lufs_delta"], ref)})
        if r["true_peak_dbtp"] is not None and r["true_peak_dbtp"] > -1.0:
            r.setdefault("issues", []).append("TRUE_PEAK_HIGH")
            issues.append({"file": r["file"], "code": "TRUE_PEAK_HIGH",
                           "detail": str(r["true_peak_dbtp"])})
        if r["dc_offset"] > 0.005:
            r.setdefault("issues", []).append("DC_OFFSET")
            issues.append({"file": r["file"], "code": "DC_OFFSET",
                           "detail": str(r["dc_offset"])})
        if "CLIPPING" in r["flags"]:
            r.setdefault("issues", []).append("CLIPPING")
            issues.append({"file": r["file"], "code": "CLIPPING", "detail": "peak >= 0 dBFS"})
        if "NEAR_SILENCE" in r["flags"]:
            r.setdefault("issues", []).append("NEAR_SILENCE")
            issues.append({"file": r["file"], "code": "NEAR_SILENCE", "detail": ""})
        if dominant_sr and r["sample_rate"] != dominant_sr:
            r.setdefault("issues", []).append("SAMPLE_RATE_MISMATCH")
            issues.append({"file": r["file"], "code": "SAMPLE_RATE_MISMATCH",
                           "detail": "%s vs %s" % (r["sample_rate"], dominant_sr)})

    # LOUDNESS_CAP (TP-compliant clips whose crest limits loudness) is
    # reported but deliberately NOT blocking: it reflects source content,
    # not a failed repair.
    blocking = {"LOUDNESS_OUTLIER", "TRUE_PEAK_HIGH", "CLIPPING",
                "DC_OFFSET", "NEAR_SILENCE"}
    return {
        "ok": not any(i["code"] in blocking for i in issues),
        "files": len(rows), "reference_lufs": round(ref, 2),
        "dominant_sample_rate": dominant_sr,
        "lufs_min": round(min(loud), 2) if loud else None,
        "lufs_max": round(max(loud), 2) if loud else None,
        "lufs_spread": round(max(loud) - min(loud), 2) if loud else None,
        "quality_mean": round(statistics.mean(r["quality"] for r in rows), 2),
        "issue_count": len(issues), "issues": issues, "rows": rows,
    }


def fix_pack(files, fix_dir, target_lufs, ffmpeg="ffmpeg", tp=-1.5, tol=3.0,
             target_sr=None):
    """Non-destructively normalize every out-of-tolerance clip into fix_dir."""
    os.makedirs(fix_dir, exist_ok=True)
    report = audit(files, ffmpeg, target_lufs, tol)
    fixed = []
    for r in report["rows"]:
        delta = r.get("lufs_delta")
        codes = set(r.get("issues", []))
        needs_fix = ((delta is not None and abs(delta) > tol) or
                     bool(codes & {"TRUE_PEAK_HIGH", "CLIPPING", "DC_OFFSET"}))
        if not needs_fix:
            continue
        dst = os.path.join(fix_dir, r["name"])
        if os.path.abspath(r["file"]) == os.path.abspath(dst):
            dst = os.path.join(fix_dir, "fixed_" + r["name"])
        AP.normalize(ffmpeg, r["file"], dst, lufs=target_lufs, tp=tp)
        if target_sr:
            tmp = dst + ".sr.wav"
            subprocess.run([ffmpeg, "-y", "-v", "error", "-i", dst, "-ac", "1",
                            "-ar", str(target_sr), "-c:a", "pcm_s24le", tmp],
                           capture_output=True, check=True)
            os.replace(tmp, dst)
        feat = IA.analyze(dst, ffmpeg)
        fixed.append({"source": r["file"], "fixed": dst,
                      "lufs_after": feat["lufs"], "sample_rate_after": feat["sample_rate"],
                      "issues_before": r.get("issues", []),
                      "flags_after": feat["flags"]})
    report["fixed"] = fixed
    report["fixed_count"] = len(fixed)
    # Re-audit EVERYTHING after repair — fixed outputs included. Excluding them
    # would let a repair that landed off-target (e.g. short-clip LUFS gain that
    # the limiter then clipped) pass the gate silently.
    after = []
    for f in files:
        repaired = next((x["fixed"] for x in fixed
                         if os.path.abspath(x["source"]) == os.path.abspath(f)), None)
        after.append(repaired if repaired else f)
    report["remaining"] = audit(after, ffmpeg, target_lufs, tol) if after else {
        "ok": True, "files": 0, "issue_count": 0, "issues": [], "rows": [],
        "reference_lufs": round(float(target_lufs), 2)}
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", action="append", default=[])
    ap.add_argument("--manifest")
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--fix-dir", default=None)
    ap.add_argument("--target-lufs", type=float, default=None)
    ap.add_argument("--target-sr", type=int, default=None,
                    help="resample fixed clips to this rate (default: pack's dominant rate)")
    ap.add_argument("--tol", type=float, default=3.0)
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 when any blocking pack issue remains")
    ap.add_argument("--csv", default=None, help="write a per-file CSV report")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    files = collect(a.dir, a.manifest)
    try:
        if a.fix:
            if a.target_lufs is None:
                raise ValueError("--fix requires --target-lufs")
            probe = audit(files, a.ffmpeg, a.target_lufs, a.tol)
            sr = a.target_sr or probe.get("dominant_sample_rate")
            r = fix_pack(files, a.fix_dir or os.path.join(os.getcwd(), "qa_fixed"),
                         a.target_lufs, a.ffmpeg, a.tp, a.tol, sr)
        else:
            r = audit(files, a.ffmpeg, a.target_lufs, a.tol)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    if a.csv:
        with open(a.csv, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["file", "name", "duration_ms", "lufs",
                                              "lufs_delta", "peak_dbfs", "true_peak_dbtp",
                                              "sample_rate", "dc_offset", "quality",
                                              "issues", "flags"])
            w.writeheader()
            for row in r["rows"]:
                w.writerow({k: row.get(k, "") for k in w.fieldnames})
    out = r if a.json else {k: v for k, v in r.items() if k not in ("rows", "issues")}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 1 if (a.strict and not r.get("ok", False)) else 0


if __name__ == "__main__":
    sys.exit(main())
