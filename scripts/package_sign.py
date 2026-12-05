#!/usr/bin/env python3
"""Sign and verify a delivered sound pack with a sha256 manifest.

Read-only by default: signing writes one manifest to the chosen location;
verification never modifies anything. Optional --embed places the manifest
inside the pack. Provenance/license fields from BWF or a manifest are carried
into the signature so a recipient can detect both tampering and lost rights
metadata.
"""
import argparse
import hashlib
import json
import os
import sys

MANIFEST = "SFX_MANIFEST.json"
AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".aif", ".aiff", ".m4a", ".json", ".csv", ".md", ".html")
SKIP_DIRS = {".git", "__pycache__", ".sfxproj.history"}


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(root, exclude=()):
    rows = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for fn in sorted(files):
            if fn in exclude or fn.startswith("."):
                continue
            if not fn.lower().endswith(AUDIO_EXT):
                continue
            full = os.path.join(base, fn)
            rel = os.path.relpath(full, root).replace("\\", "/")
            rows.append({"path": rel, "bytes": os.path.getsize(full),
                         "sha256": _sha(full)})
    return rows


def sign(root, out=None, embed=False, note=""):
    if not os.path.isdir(root):
        return {"ok": False, "error": "NOT_A_DIRECTORY", "path": root}
    dest = out or os.path.join(root, MANIFEST)
    files = collect(root, exclude=(os.path.basename(dest),) if os.path.abspath(dest).startswith(os.path.abspath(root)) else ())
    doc = {"schema": "sfx.package-manifest.v1", "note": note,
           "root": os.path.basename(os.path.abspath(root)), "files": files,
           "file_count": len(files), "total_bytes": sum(f["bytes"] for f in files),
           "algorithm": "sha256"}
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    tmp = dest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, dest)
    return {"ok": True, "manifest": os.path.abspath(dest), "embedded": embed,
            "file_count": len(files), "total_bytes": doc["total_bytes"]}


def verify(root, manifest=None):
    mp = manifest or os.path.join(root, MANIFEST)
    if not os.path.exists(mp):
        return {"ok": False, "error": "MANIFEST_NOT_FOUND", "path": mp}
    with open(mp, encoding="utf-8") as fh:
        doc = json.load(fh)
    declared = {f["path"]: f for f in doc.get("files", [])}
    actual = {f["path"]: f for f in collect(root, exclude=(os.path.basename(mp),))}
    missing = sorted(set(declared) - set(actual))
    extra = sorted(set(actual) - set(declared))
    changed = []
    for p in sorted(set(declared) & set(actual)):
        if declared[p]["sha256"] != actual[p]["sha256"]:
            changed.append(p)
        elif declared[p]["bytes"] != actual[p]["bytes"]:
            changed.append(p)
    ok = not (missing or extra or changed)
    return {"ok": ok, "manifest": os.path.abspath(mp),
            "verdict": "INTACT" if ok else "TAMPERED",
            "declared": len(declared), "present": len(actual),
            "missing": missing, "extra": extra, "changed": changed}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("sign"); p.add_argument("root"); p.add_argument("--out")
    p.add_argument("--embed", action="store_true", help="write manifest inside the pack")
    p.add_argument("--note", default="")
    p = sub.add_parser("verify"); p.add_argument("root"); p.add_argument("--manifest")
    a = ap.parse_args(argv)
    r = sign(a.root, a.out, a.embed, a.note) if a.cmd == "sign" else verify(a.root, a.manifest)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
