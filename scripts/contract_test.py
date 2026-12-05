#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Executable acceptance contracts for sound effects (CI-friendly).

A contract is a JSON list of assertions over measurable audio features. It is
the receiving side of the SEDS design document: SEDS says how to make a sound,
a contract says what counts as acceptable. Same deterministic pipeline means
a contract can be re-run months later and yield the same verdict.

Assertion shape:
  {"id": "sfx_confirm_ok.wav",                 # basename or relative path
   "assert": {
      "duration_ms":   {"min": 80, "max": 150},
      "true_peak_dbtp":{"max": -1.5},
      "lufs":          {"min": -20, "max": -16},
      "attack_ms":     {"max": 20},
      "no_dc":         true,
      "spectral_centroid_hz": {"min": 2000, "max": 6000},
      "loop_seam_db":  {"min": -40}           # only for loop:true clips
   }}
Supported operators: min, max, eq, ne, in (list), not_in (list), true, false.
Available features come from inspect_audio.analyze() plus `loop_seam_db`
(computed here from the first/last 100ms).

Commands:
  run     CONTRACT.json --root DIR [--ffmpeg F] [--json OUT] [--strict]
  check   --root DIR --auto [--ffmpeg F]        # derive contract from SEDS
  example                                      # print a sample contract
Exit 0 = all assertions pass, 1 = failures, 2 = contract/IO error.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

OPS = ("min", "max", "eq", "ne", "in", "not_in", "true", "false")
FEATURES = ("duration_ms", "peak_dbfs", "rms_dbfs", "crest_factor_db",
            "spectral_centroid_hz", "spectral_flatness", "lufs",
            "true_peak_dbtp", "attack_ms", "decay_ms", "zcr", "dc_offset",
            "loop_seam_db")


def _example():
    return {"version": 1, "description": "example UI click contract",
            "assertions": [
                {"id": "sfx_confirm_ok.wav",
                 "assert": {"duration_ms": {"min": 80, "max": 400},
                            "true_peak_dbtp": {"max": -1.0},
                            "no_dc": True,
                            "spectral_centroid_hz": {"min": 800, "max": 9000}}},
                {"id": "sfx_error.wav",
                 "assert": {"duration_ms": {"min": 100, "max": 900},
                            "attack_ms": {"max": 30}}}
            ]}


def _loop_seam(sig, sr, ms=100):
    n = max(8, int(sr * ms / 1000.0))
    sig = np.asarray(sig, dtype=np.float64)
    if len(sig) < 2 * n:
        return None
    head, tail = sig[:n], sig[-n:]
    return float(20.0 * math.log10(max(1e-9, float(np.sqrt(np.mean((head - tail) ** 2))))))


def _features(path, ffmpeg):
    f = IA.analyze(path, ffmpeg)
    sig, sr = IA.decode(ffmpeg, path, 48000)
    out = {}
    for k in FEATURES:
        if k in f:
            out[k] = f[k]
    out["dc_offset"] = f.get("dc_offset",
                             abs(float(np.mean(sig))) if len(sig) else 0.0)
    out["attack_ms"] = f.get("attack_ms", 0.0)
    out["decay_ms"] = f.get("decay_ms", 0.0)
    out["zcr"] = f.get("zcr", 0.0)
    seam = _loop_seam(sig, sr)
    if seam is not None:
        out["loop_seam_db"] = round(seam, 2)
    return out, f


def _eval(value, rule):
    """Return (passed, detail) for one operator dict or literal bool."""
    if isinstance(rule, bool):
        if rule:
            return (bool(value) if value is not None else False,
                    "truthy" if value else "falsy/missing")
        return (not value if value is not None else False,
                "falsy" if not value else "truthy")
    if not isinstance(rule, dict):
        return (value == rule, "eq %s" % rule)
    if value is None:
        return (False, "feature missing")
    for op, target in rule.items():
        if op == "min":
            if not (isinstance(value, (int, float)) and value >= target):
                return (False, "%s < min %s" % (value, target))
        elif op == "max":
            if not (isinstance(value, (int, float)) and value <= target):
                return (False, "%s > max %s" % (value, target))
        elif op == "eq":
            if value != target:
                return (False, "%s != %s" % (value, target))
        elif op == "ne":
            if value == target:
                return (False, "%s == %s" % (value, target))
        elif op == "in":
            if value not in target:
                return (False, "%s not in %s" % (value, target))
        elif op == "not_in":
            if value in target:
                return (False, "%s in %s" % (value, target))
        elif op == "true":
            if not bool(value):
                return (False, "not true")
        elif op == "false":
            if bool(value):
                return (False, "not false")
        else:
            return (False, "unknown operator %s" % op)
    return (True, "ok")


def run(contract, root, ffmpeg="ffmpeg", strict=False):
    assertions = contract.get("assertions") if isinstance(contract, dict) else contract
    if not isinstance(assertions, list):
        return {"ok": False, "error": "BAD_CONTRACT", "verdict": "ERROR"}
    results, cache = [], {}
    for a in assertions:
        aid = a.get("id")
        if not aid:
            results.append({"id": None, "ok": False, "error": "missing id"})
            continue
        path = aid if os.path.isabs(aid) else os.path.join(root, aid)
        if not os.path.isfile(path):
            results.append({"id": aid, "ok": False, "error": "FILE_MISSING"})
            continue
        if path not in cache:
            try:
                cache[path] = _features(path, ffmpeg)
            except Exception as e:  # noqa: BLE001
                cache[path] = (None, {"error": str(e)})
        feats, raw = cache[path]
        if feats is None:
            results.append({"id": aid, "ok": False, "error": raw.get("error")})
            continue
        checks = []
        for key, rule in (a.get("assert") or {}).items():
            if key == "no_dc":
                ok, detail = _eval(abs(feats.get("dc_offset", 0.0)) < 0.001, rule)
            else:
                ok, detail = _eval(feats.get(key), rule)
            checks.append({"feature": key, "rule": rule, "observed":
                           feats.get(key), "ok": ok, "detail": detail})
        results.append({"id": aid, "ok": all(c["ok"] for c in checks),
                        "checks": checks})

    passed = sum(1 for r in results if r["ok"])
    failed = len(results) - passed
    verdict = "PASS" if failed == 0 else "FAIL"
    if strict and any(r.get("error") for r in results):
        verdict = "FAIL"
    return {"ok": verdict == "PASS", "verdict": verdict, "total": len(results),
            "passed": passed, "failed": failed, "results": results,
            "features_used": sorted({c["feature"] for r in results
                                     for c in r.get("checks", [])})}


def auto_contract(root, ffmpeg="ffmpeg"):
    """Derive a conservative contract from every audio file under root."""
    files = []
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(names):
            if fn.lower().endswith((".wav", ".ogg", ".mp3", ".flac")):
                files.append(os.path.relpath(os.path.join(base, fn), root).replace("\\", "/"))
    assertions = []
    for rel in files:
        feats, _ = _features(os.path.join(root, rel), ffmpeg)
        a = {"id": rel, "assert": {
            "duration_ms": {"min": round(feats.get("duration_ms", 0) * 0.5, 1),
                            "max": round(feats.get("duration_ms", 0) * 1.5, 1)},
            "true_peak_dbtp": {"max": 0.0},
            "no_dc": True}}
        if feats.get("spectral_centroid_hz"):
            c = feats["spectral_centroid_hz"]
            a["assert"]["spectral_centroid_hz"] = {"min": round(c * 0.5), "max": round(c * 1.5)}
        assertions.append(a)
    return {"version": 1, "auto_generated": True, "assertions": assertions}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("contract")
    p.add_argument("--root", default=".")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--json", dest="json_out")
    p.add_argument("--strict", action="store_true")
    p = sub.add_parser("check")
    p.add_argument("--root", required=True)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--out")
    p = sub.add_parser("example")
    a = ap.parse_args(argv)
    if a.cmd == "example":
        out = _example()
    elif a.cmd == "check":
        out = auto_contract(a.root, a.ffmpeg)
        out["ok"] = True
        if a.out:
            with open(a.out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    else:
        doc = json.load(open(a.contract, encoding="utf-8"))
        out = run(doc, a.root, a.ffmpeg, a.strict)
        if a.json_out:
            with open(a.json_out, "w", encoding="utf-8") as fh:
                json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
