#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-check the skill installation and report concrete repair actions.

Useful before a delivery run or when moving the skill to another machine.
Covers Python/runtime, optional backends, the bundled library/bank, cached
audio, script integrity and the MCP surface. Never installs or deletes
anything: it only reports and tells you the exact command to fix each issue.

  python scripts/doctor.py
  python scripts/doctor.py --json
"""

import argparse
import importlib.util
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)


def _module(name):
    return importlib.util.find_spec(name) is not None


def _check(name, ok, detail, fix, core=True, warn_only=False):
    status = "OK" if ok else ("WARN" if warn_only else "MISSING")
    return {"name": name, "status": status, "detail": detail,
            "fix": "" if ok else fix, "core": core and not warn_only}


def run():
    checks = []
    checks.append(_check("python", sys.version_info >= (3, 9),
                         sys.version.split()[0], "Use Python 3.9+"))
    checks.append(_check("numpy", _module("numpy"),
                         "importable" if _module("numpy") else "not installed",
                         "pip install numpy"))
    checks.append(_check("ffmpeg", bool(shutil.which("ffmpeg")),
                         shutil.which("ffmpeg") or "not on PATH",
                         "Install ffmpeg and put it on PATH; only exact-synth "
                         "paths work without it"))
    checks.append(_check("ffprobe", bool(shutil.which("ffprobe")),
                         shutil.which("ffprobe") or "not on PATH",
                         "Install ffprobe (usually bundled with ffmpeg)",
                         warn_only=True))

    for mod, why in (("requests", "commercial HTTP providers"),
                     ("jsonschema", "strict SEDS schema validation"),
                     ("onnxruntime", "optional ONNX semantic backend"),
                     ("tokenizers", "optional ONNX semantic backend"),
                     ("sentence_transformers", "legacy semantic backend")):
        checks.append(_check("py:" + mod, _module(mod), why,
                             "pip install " + mod, warn_only=True))

    skill_md = os.path.join(ROOT, "SKILL.md")
    checks.append(_check("SKILL.md", os.path.isfile(skill_md),
                         skill_md if os.path.isfile(skill_md) else "missing",
                         "Reinstall the skill package"))

    idx = os.path.join(ROOT, "library", "index.json")
    n_sounds = 0
    if os.path.isfile(idx):
        try:
            with open(idx, encoding="utf-8") as f:
                n_sounds = len(json.load(f).get("sounds", []))
        except Exception as e:  # noqa: BLE001
            n_sounds = -1
            checks.append(_check("library/index.json parse", False, str(e),
                                 "Restore library/index.json from the package"))
    checks.append(_check("library/index.json", n_sounds > 0,
                         "%d curated entries" % max(n_sounds, 0),
                         "Restore library/index.json from the package"))

    bank = os.path.join(ROOT, "library", "procedural_bank.json")
    n_bank = 0
    if os.path.isfile(bank):
        try:
            with open(bank, encoding="utf-8") as f:
                n_bank = len(json.load(f).get("entries", []))
        except Exception:  # noqa: BLE001
            n_bank = -1
    checks.append(_check("procedural bank", n_bank > 0,
                         "%d designs" % max(n_bank, 0),
                         "Restore library/procedural_bank.json"))

    sounds_dir = os.path.join(ROOT, "library", "sounds")
    n_files = len([f for f in os.listdir(sounds_dir)
                   if f.lower().endswith((".wav", ".ogg", ".mp3"))]) \
        if os.path.isdir(sounds_dir) else 0
    checks.append(_check("cached audio", n_files > 0,
                         "%d files in library/sounds" % n_files,
                         "python scripts/download_samples.py", warn_only=True))

    py_files = [f for f in os.listdir(HERE) if f.endswith(".py")]
    checks.append(_check("scripts", len(py_files) >= 30,
                         "%d python tools" % len(py_files),
                         "Reinstall the skill package"))

    try:
        import mcp_server
        n_tools = len(mcp_server.TOOLS)
        checks.append(_check("mcp tools", n_tools >= 82,
                             "%d tools exposed" % n_tools,
                             "Reinstall scripts/mcp_server.py"))
    except Exception as e:  # noqa: BLE001
        checks.append(_check("mcp tools", False, str(e),
                             "Reinstall scripts/mcp_server.py"))

    bad_syntax = []
    for f in py_files:
        try:
            with open(os.path.join(HERE, f), encoding="utf-8") as fh:
                compile(fh.read(), f, "exec")
        except SyntaxError as e:
            bad_syntax.append("%s:%s" % (f, e.lineno))
    checks.append(_check("script syntax", not bad_syntax,
                         ", ".join(bad_syntax) if bad_syntax else "all compile",
                         "Repair or reinstall the listed scripts"))

    missing_core = [c["name"] for c in checks if c["core"] and c["status"] != "OK"]
    warns = [c["name"] for c in checks if c["status"] == "WARN"]
    return {"root": os.path.abspath(ROOT), "python": sys.version.split()[0],
            "checks": checks, "missing_core": missing_core, "warnings": warns,
            "ready": not missing_core,
            "summary": ("READY" if not missing_core else "NOT READY") +
                       (" (%d optional warnings)" % len(warns) if warns else ""),
            "cleanup": "Delete this skill directory to remove it completely; "
                       "optional packages listed in scripts/requirements.txt "
                       "can be uninstalled with pip."}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rep = run()
    if a.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print("sound-effect-resolver doctor: " + rep["summary"])
        for c in rep["checks"]:
            print("  [%-7s] %-26s %s" %
                  (c["status"], c["name"], c["detail"]))
            if c["fix"]:
                print("           fix: " + c["fix"])
        print("\n" + rep["cleanup"])
    return 0 if rep["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
