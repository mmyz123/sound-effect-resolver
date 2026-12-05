#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Delivery presets for real platform loudness rules, with an audit gate.

Loudness numbers in audio_post are parameters; this module turns them into
named, auditable targets so a pack can be checked against the place it is
going instead of an arbitrary -16 LUFS.

  python scripts/platform_targets.py list
  python scripts/platform_targets.py normalize clip.wav --out youtube.wav --target youtube
  python scripts/platform_targets.py audit ./delivery --target game --strict
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import audio_post as AP  # noqa: E402
import inspect_audio as IA  # noqa: E402

TARGETS = {
    "ebu_r128":   {"lufs": -23.0, "tp": -1.0, "tol": 1.0,
                   "use": "EBU R128 broadcast", "format": "wav/24-bit"},
    "youtube":    {"lufs": -14.0, "tp": -1.0, "tol": 1.5,
                   "use": "YouTube", "format": "aac/ogg"},
    "spotify":    {"lufs": -14.0, "tp": -1.0, "tol": 1.5,
                   "use": "Spotify (normalization reference)", "format": "ogg/mp3"},
    "apple_music": {"lufs": -16.0, "tp": -1.0, "tol": 1.5,
                    "use": "Apple Music reference", "format": "aac"},
    "podcast":    {"lufs": -16.0, "tp": -1.0, "tol": 1.0,
                   "use": "Apple Podcasts / speech", "format": "mp3"},
    "game":       {"lufs": -18.0, "tp": -1.5, "tol": 2.0,
                   "use": "game audio bus", "format": "wav"},
    "mobile_ui":  {"lufs": -20.0, "tp": -2.0, "tol": 2.5,
                   "use": "mobile UI / short cues", "format": "wav/ogg"},
    "web":        {"lufs": -16.0, "tp": -1.0, "tol": 2.0,
                   "use": "web audio", "format": "ogg/mp3"},
}


def plan(name):
    if name not in TARGETS:
        raise ValueError("unknown target: %s (choose %s)" %
                         (name, ",".join(sorted(TARGETS))))
    t = dict(TARGETS[name])
    t["name"] = name
    return t


def normalize(ffmpeg, src, dst, name):
    t = plan(name)
    AP.normalize(ffmpeg, src, dst, lufs=t["lufs"], tp=t["tp"])
    # loudnorm can overshoot the ceiling on short clips; cap with headroom
    cap = 10 ** ((t["tp"] - 0.5) / 20.0) * 0.97
    safe = dst + ".cap.wav"
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", dst,
                    "-af", "alimiter=limit=%.5f:level=false" % cap,
                    "-ar", "48000", "-c:a", "pcm_s24le", safe],
                   check=True, capture_output=True)
    os.replace(safe, dst)
    feat = IA.analyze(dst, ffmpeg)
    ok = (feat["lufs"] is not None and
          abs(feat["lufs"] - t["lufs"]) <= t["tol"] and
          feat["true_peak_dbtp"] is not None and
          feat["true_peak_dbtp"] <= t["tp"] + 0.3)
    return {"target": plan(name), "input": os.path.abspath(src),
            "output": os.path.abspath(dst), "measured_lufs": feat["lufs"],
            "measured_tp": feat["true_peak_dbtp"],
            "duration_ms": feat["duration_ms"], "ok": bool(ok)}


def audit(ffmpeg, dirs, name, strict=False):
    t = plan(name)
    files = []
    for d in dirs:
        for root, _sub, names in os.walk(d):
            for f in names:
                if f.lower().endswith((".wav", ".ogg", ".mp3", ".flac", ".m4a")):
                    files.append(os.path.join(root, f))
    rows = []
    for f in files:
        try:
            feat = IA.analyze(f, ffmpeg)
            lufs = feat["lufs"]
            tp = feat["true_peak_dbtp"]
            issues = []
            if lufs is None or abs(lufs - t["lufs"]) > t["tol"]:
                issues.append("LOUDNESS")
            if tp is not None and tp > t["tp"] + 0.3:
                issues.append("TRUE_PEAK")
            rows.append({"file": os.path.relpath(f, dirs[0]) if len(dirs) == 1 else f,
                         "lufs": lufs, "tp": tp, "issues": issues,
                         "ok": not issues})
        except Exception as e:  # noqa: BLE001
            rows.append({"file": f, "issues": ["UNREADABLE"], "ok": False,
                         "error": str(e)})
    report = {"target": t, "files": len(files),
              "passed": sum(1 for r in rows if r["ok"]),
              "failed": sum(1 for r in rows if not r["ok"]),
              "strict": strict,
              "ok": sum(1 for r in rows if not r["ok"]) == 0,
              "rows": rows}
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["list", "plan", "normalize", "audit"])
    ap.add_argument("src", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--dir", action="append", default=[])
    ap.add_argument("--target", default="game")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.command == "list":
        print(json.dumps(TARGETS, ensure_ascii=False, indent=2))
        return 0
    if a.command == "plan":
        print(json.dumps(plan(a.target), ensure_ascii=False, indent=2))
        return 0
    if a.command == "normalize":
        if not a.src or not a.out:
            ap.error("normalize needs SRC and --out")
        print(json.dumps(normalize(a.ffmpeg, a.src, a.out, a.target),
                         ensure_ascii=False, indent=2))
        return 0
    if not a.dir:
        ap.error("audit needs --dir")
    rep = audit(a.ffmpeg, a.dir, a.target, a.strict)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 1 if (a.strict and not rep["ok"]) else 0


if __name__ == "__main__":
    sys.exit(main())
