#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit provenance and license readiness of a library and/or a delivered pack.

A resolver can pick a perfectly matching clip that is still illegal to ship.
This tool checks three things the matcher cannot:

  1. Every library entry has a usable license for commercial delivery and a
     real source (not a placeholder).
  2. Every referenced audio file actually exists.
  3. A delivered pack's manifest and embedded metadata agree, and no file
     ships untagged or with a restricted license.

Usage:
  python scripts/license_audit.py
  python scripts/license_audit.py --dir ./sfx_pack --strict
  python scripts/license_audit.py --library other/index.json --json

Exit codes: 0 = report produced, 1 = --strict and blocking issues found,
2 = input error. No third-party deps; ffprobe is optional.
"""

import argparse
import csv
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import resolve as R  # noqa: E402

COMMERCIAL_OK = {"commercial_safe", "royalty_free"}
RESTRICTED = {"non_commercial"}
AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aac")


def classify(license_value):
    value = str(license_value or "").strip().lower()
    if value in COMMERCIAL_OK:
        return "OK"
    if value in RESTRICTED:
        return "RESTRICTED"
    if not value:
        return "UNKNOWN"
    return "UNKNOWN"


def audit_library(library_path):
    with open(library_path, encoding="utf-8") as f:
        lib = json.load(f)
    lib_dir = os.path.dirname(os.path.abspath(library_path))
    issues = []
    counts = {"OK": 0, "RESTRICTED": 0, "UNKNOWN": 0}
    entries = lib.get("sounds", [])
    for e in entries:
        sid = e.get("id") or "<unnamed>"
        state = classify(e.get("license"))
        counts[state] += 1
        if state != "OK":
            issues.append({"where": "library", "item": sid, "level": "blocking",
                           "reason": "license=%r is not commercial-safe" %
                           e.get("license")})
        source = str(e.get("source") or "")
        if not source:
            issues.append({"where": "library", "item": sid, "level": "warning",
                           "reason": "missing source provenance"})
        elif "PLACEHOLDER" in source.upper():
            issues.append({"where": "library", "item": sid, "level": "warning",
                           "reason": "synthetic placeholder, not a licensed recording"})
        rel = e.get("file")
        if rel and not os.path.exists(os.path.join(lib_dir, rel)):
            issues.append({"where": "library", "item": sid, "level": "blocking",
                           "reason": "referenced file missing: %s" % rel})
    return {
        "path": os.path.abspath(library_path),
        "entries": len(entries),
        "by_status": counts,
        "issues": issues,
    }


def _probe_metadata(ffprobe, path):
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                            "format_tags", "-of", "json", path],
                           capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            return {}
        data = json.loads(r.stdout)
        return (data.get("format") or {}).get("tags") or {}
    except Exception:  # noqa: BLE001 - ffprobe optional
        return {}


def audit_delivery(dir_path, ffprobe="ffprobe"):
    issues = []
    counts = {"OK": 0, "RESTRICTED": 0, "UNKNOWN": 0}
    manifest = os.path.join(dir_path, "manifest.csv")
    declared = {}
    if os.path.exists(manifest):
        with open(manifest, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                fp = row.get("file")
                if fp:
                    declared[os.path.basename(fp).lower()] = row.get("license") or ""
        # SEDS manifests have no license column in older packs; batch packs do.
        if not declared:
            issues.append({"where": "delivery", "item": "manifest.csv",
                           "level": "warning",
                           "reason": "manifest has no file/license mapping"})
    else:
        issues.append({"where": "delivery", "item": dir_path, "level": "warning",
                       "reason": "no manifest.csv in delivery folder"})

    files = sorted(f for f in os.listdir(dir_path)
                   if f.lower().endswith(AUDIO_EXT))
    for name in files:
        path = os.path.join(dir_path, name)
        tags = _probe_metadata(ffprobe, path)
        embedded = ""
        for key in ("comment", "description", "license", "LICENSE"):
            if key in tags:
                text = str(tags[key])
                for chunk in text.split(";"):
                    if chunk.strip().lower().startswith("license="):
                        embedded = chunk.split("=", 1)[1].strip()
                        break
            if embedded:
                break
        written = embedded or declared.get(name.lower(), "")
        state = classify(written)
        counts[state] += 1
        if state != "OK":
            issues.append({"where": "delivery", "item": name, "level": "blocking",
                           "reason": "license=%r is not commercial-safe" % written})
        if not embedded:
            issues.append({"where": "delivery", "item": name, "level": "warning",
                           "reason": "no embedded provenance metadata (run audio_post tag)"})
        elif embedded and written and embedded.lower() != str(declared.get(
                name.lower(), embedded)).lower():
            issues.append({"where": "delivery", "item": name, "level": "warning",
                           "reason": "manifest and embedded license disagree"})

    return {
        "dir": os.path.abspath(dir_path),
        "audio_files": len(files),
        "by_status": counts,
        "issues": issues,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Audit license and provenance readiness.")
    ap.add_argument("--library", default=R.DEFAULT_LIBRARY)
    ap.add_argument("--dir", default=None, help="Delivery folder to audit (optional)")
    ap.add_argument("--delivery-only", action="store_true",
                    help="Audit only the delivery folder (ignore library placeholders)")
    ap.add_argument("--ffprobe", default="ffprobe")
    ap.add_argument("--strict", action="store_true",
                    help="Exit 1 on any blocking issue (restricted/unknown/missing file)")
    ap.add_argument("--json", action="store_true",
                    help="Print compact JSON (the default output is pretty JSON)")
    args = ap.parse_args(argv)

    if args.delivery_only and not args.dir:
        print(json.dumps({"error": "--delivery-only requires --dir"}), file=sys.stderr)
        return 2

    try:
        lib_report = None if args.delivery_only else audit_library(args.library)
        report = {"library": lib_report, "delivery": None}
        if args.dir:
            if not os.path.isdir(args.dir):
                print(json.dumps({"error": "no such directory: %s" % args.dir}),
                      file=sys.stderr)
                return 2
            report["delivery"] = audit_delivery(args.dir, args.ffprobe)
        blocking = [i for part in (report["library"], report["delivery"])
                    if part for i in part["issues"] if i["level"] == "blocking"]
        report["blocking_count"] = len(blocking)
        report["warning_count"] = sum(
            1 for part in (report["library"], report["delivery"])
            if part for i in part["issues"] if i["level"] == "warning")
        report["commercial_ready"] = not blocking
        report["verdict"] = "PASS" if not blocking else "FAIL"
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if (args.strict and blocking) else 0


if __name__ == "__main__":
    sys.exit(main())
