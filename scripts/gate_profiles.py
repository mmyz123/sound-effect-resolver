#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Named gate profiles so thresholds live in one place.

check_audio uses a set of hardcoded LUFS/peak/duration limits; platform_targets
has its own table. This centralises the gates into versioned profiles
(internal / platform / broadcast) and runs a measured report against whichever
profile the release needs, returning per-rule pass/fail and the profile version.

  python scripts/gate_profiles.py list
  python scripts/gate_profiles.py check --report inspect.json --profile broadcast
  python scripts/gate_profiles.py check --report inspect.json --profile internal --out gate.json

stdlib only; consumes the JSON produced by inspect_audio / check_audio.
"""

import argparse
import json
import sys

VERSION = "2026.12"
PROFILES = {
    "internal": {"lufs_min": -24.0, "lufs_max": -12.0, "tp_max": -1.0,
                 "duration_min_ms": 30, "sample_rate_min": 22050,
                 "license_commercial": False},
    "platform": {"lufs_min": -23.0, "lufs_max": -14.0, "tp_max": -1.5,
                 "duration_min_ms": 40, "sample_rate_min": 44100,
                 "license_commercial": True},
    "broadcast": {"lufs_min": -24.0, "lufs_max": -22.0, "tp_max": -2.0,
                  "duration_min_ms": 50, "sample_rate_min": 48000,
                  "license_commercial": True},
}


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def check(report, profile="internal"):
    if profile not in PROFILES:
        return {"ok": False, "error": "UNKNOWN_PROFILE",
                "available": sorted(PROFILES)}
    rules = PROFILES[profile]
    rows = []
    lufs = _num(report.get("lufs"))
    tp = _num(report.get("true_peak_db") or report.get("tp"))
    dur = _num(report.get("duration_ms"))
    sr = _num(report.get("sample_rate") or report.get("sr"))

    def add(name, value, ok, expected):
        rows.append({"rule": name, "value": value, "expected": expected,
                     "pass": bool(ok)})

    if lufs is None:
        add("lufs", None, False, "[%.1f, %.1f]" % (rules["lufs_min"], rules["lufs_max"]))
    else:
        add("lufs", lufs, rules["lufs_min"] <= lufs <= rules["lufs_max"],
            "[%.1f, %.1f]" % (rules["lufs_min"], rules["lufs_max"]))
    if tp is None:
        add("true_peak_db", None, False, "<= %.1f" % rules["tp_max"])
    else:
        add("true_peak_db", tp, tp <= rules["tp_max"], "<= %.1f" % rules["tp_max"])
    if dur is not None:
        add("duration_ms", dur, dur >= rules["duration_min_ms"],
            ">= %s" % rules["duration_min_ms"])
    if sr is not None:
        add("sample_rate", sr, sr >= rules["sample_rate_min"],
            ">= %s" % rules["sample_rate_min"])
    # A report may carry per-file rows; aggregate their flags.
    files = report.get("files") or report.get("rows") or []
    if files:
        bad = sum(1 for f in files if isinstance(f, dict) and f.get("flags"))
        add("file_flags", bad, bad == 0, "0 flagged files")

    passed = sum(1 for r in rows if r["pass"])
    return {"ok": True, "profile": profile, "version": VERSION,
            "rules": rules, "rows": rows, "passed": passed, "total": len(rows),
            "verdict": "PASS" if passed == len(rows) else "FAIL",
            "failed_rules": [r["rule"] for r in rows if not r["pass"]]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list")
    p = sub.add_parser("check")
    p.add_argument("--report", required=True)
    p.add_argument("--profile", default="internal")
    p.add_argument("--out")
    args = ap.parse_args(argv)
    if args.cmd == "list":
        rep = {"ok": True, "version": VERSION, "profiles": PROFILES}
    elif args.cmd == "check":
        with open(args.report, encoding="utf-8") as f:
            report = json.load(f)
        rep = check(report, args.profile)
    else:
        ap.print_help()
        return 2
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if getattr(args, "out", None):
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
