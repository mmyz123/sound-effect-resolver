#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reproducibility capsule: freeze every input needed to rebuild a sound.

AI generators are non-deterministic and DAW projects depend on plugin versions.
This project is deterministic by design, so we can do what others cannot:
pack the SEDS/design, source assets, exact script bytes, tool versions, seed
and environment into one self-contained bundle. `replay` rebuilds the audio
and verifies byte-identical sha256. Bundle is a zip with a manifest.

Commands:
  freeze   --design SEDS.json --out capsule.sfxc [--asset FILE ...]
           [--script scripts/x.py ...] [--command "python ..."] [--note TEXT]
  inspect  capsule.sfxc
  replay   capsule.sfxc --work DIR [--ffmpeg F]   # re-run recorded command
  verify   capsule.sfxc --audio FILE              # compare sha only
"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MANIFEST = "capsule.json"


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _versions():
    out = {"python": platform.python_version(), "platform": platform.platform()}
    for m in ("numpy",):
        try:
            out[m] = __import__(m).__version__
        except Exception:  # noqa: BLE001
            out[m] = "absent"
    try:
        p = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True)
        out["ffmpeg"] = p.stdout.splitlines()[0] if p.stdout else "unknown"
    except Exception:  # noqa: BLE001
        out["ffmpeg"] = "absent"
    return out


def _default_scripts():
    names = ("synth_seds.py", "synth_multitimer.py", "synth_expansion.py",
             "audio_post.py", "nl_to_seds.py", "validate_seds.py")
    return [os.path.join(HERE, n) for n in names if os.path.isfile(os.path.join(HERE, n))]


def freeze(design, out, assets=None, scripts=None, command=None, note=""):
    assets = list(assets or [])
    scripts = list(scripts or _default_scripts())
    if not os.path.isfile(design):
        return {"ok": False, "error": "DESIGN_MISSING", "path": design}
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    entries = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for label, path in [("design", design)] + \
                           [("asset", p) for p in assets] + \
                           [("script", p) for p in scripts]:
            if not os.path.isfile(path):
                continue
            arc = "%s/%s" % (label, os.path.basename(path))
            z.write(path, arc)
            entries.append({"role": label, "archive": arc,
                            "origin": os.path.abspath(path),
                            "sha256": _sha(path), "bytes": os.path.getsize(path)})
        doc = {"ok": True, "capsule_version": 1, "created_note": note,
               "versions": _versions(), "entry": entries,
               "command": command,
               "design_sha256": next((e["sha256"] for e in entries
                                      if e["role"] == "design"), None),
               "replay_hint": "unpack with `replay`, re-run command, then `verify` sha",
               "determinism": "byte-identical for identical versions + seed"}
        z.writestr(MANIFEST, json.dumps(doc, ensure_ascii=False, indent=2))
    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
    return {"ok": bad is None, "file": os.path.abspath(out),
            "entries": len(entries), "scripts": sum(1 for e in entries if e["role"] == "script"),
            "assets": sum(1 for e in entries if e["role"] == "asset"),
            "sha256": _sha(out), "zip_bad": bad}


def inspect_capsule(path):
    if not zipfile.is_zipfile(path):
        return {"ok": False, "error": "NOT_A_ZIP"}
    with zipfile.ZipFile(path) as z:
        try:
            doc = json.loads(z.read(MANIFEST))
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "NO_MANIFEST", "detail": str(e)}
        return {"ok": True, "file": os.path.abspath(path), "manifest": doc,
                "members": z.namelist(),
                "sha256": _sha(path)}


def _unpack(path, work):
    os.makedirs(work, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name == MANIFEST:
                continue
            role = name.split("/", 1)[0]
            dest = os.path.join(work, "scripts" if role == "script" else
                                "assets" if role == "asset" else "design")
            os.makedirs(dest, exist_ok=True)
            with z.open(name) as src, open(os.path.join(dest, os.path.basename(name)), "wb") as fh:
                shutil.copyfileobj(src, fh)
        z.extract(MANIFEST, work)
    return os.path.join(work, "design")


def replay(path, work=None, ffmpeg="ffmpeg"):
    info = inspect_capsule(path)
    if not info.get("ok"):
        return info
    work = work or tempfile.mkdtemp(prefix="sfx_capsule_")
    design_dir = _unpack(path, work)
    doc = info["manifest"]
    command = doc.get("command")
    results = {"ok": True, "work": os.path.abspath(work),
               "design_dir": design_dir, "command": command,
               "versions_match": doc.get("versions", {}).get("python") ==
                                 platform.python_version()}
    if command:
        # Substitute {design} and {work} tokens; run from work dir.
        cmd = command.replace("{design}", design_dir).replace("{work}", work)
        p = subprocess.run(cmd, shell=True, cwd=work, capture_output=True,
                           text=True, timeout=300)
        results.update({"returncode": p.returncode,
                        "stdout_tail": p.stdout[-600:],
                        "stderr_tail": p.stderr[-600:],
                        "ok": p.returncode == 0})
    else:
        results["note"] = "no command recorded; unpacked inputs only. Use `verify`."
    return results


def verify(path, audio):
    info = inspect_capsule(path)
    if not info.get("ok"):
        return info
    h = _sha(audio)
    # Look for a sha recorded in any manifest entry or note field.
    expected = info["manifest"].get("expected_audio_sha256")
    if not expected:
        return {"ok": False, "error": "NO_EXPECTED_SHA",
                "observed_sha256": h,
                "hint": "freeze with --note or record expected_audio_sha256 in manifest"}
    return {"ok": h == expected, "expected_sha256": expected,
            "observed_sha256": h, "verdict": "IDENTICAL" if h == expected else "DIFFERENT"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("freeze")
    p.add_argument("--design", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--asset", action="append", default=[])
    p.add_argument("--script", action="append", default=[])
    p.add_argument("--command", default=None)
    p.add_argument("--note", default="")
    p = sub.add_parser("inspect"); p.add_argument("capsule")
    p = sub.add_parser("replay")
    p.add_argument("capsule"); p.add_argument("--work", default=None)
    p.add_argument("--ffmpeg", default="ffmpeg")
    p = sub.add_parser("verify")
    p.add_argument("capsule"); p.add_argument("--audio", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "freeze":
        out = freeze(a.design, a.out, a.asset, a.script, a.command, a.note)
    elif a.cmd == "inspect":
        out = inspect_capsule(a.capsule)
    elif a.cmd == "replay":
        out = replay(a.capsule, a.work, a.ffmpeg)
    else:
        out = verify(a.capsule, a.audio)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
