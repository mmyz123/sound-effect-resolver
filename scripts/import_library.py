#!/usr/bin/env python3
"""Import an external audio folder into the sound library index.

Read-only on the source directory. Dry-run by default; --apply writes the
index with a backup, --copy duplicates audio into library/sounds. Files with
unknown licence are marked `unknown` and remain excluded from commercial
results. Never rewrites or renames the original files.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aac", ".aif", ".aiff")
SKIP = {"__pycache__", ".git", ".sfxproj.history"}


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _slug(name):
    s = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", os.path.splitext(name)[0]).strip("_")
    return (s or "sfx").lower()[:48]


def _duration(path):
    try:
        with wave.open(path, "rb") as w:
            return round(w.getnframes() / float(w.getframerate()), 3)
    except Exception:
        return None


def scan(source, index_path=None, license_name="unknown", source_name=None):
    if not os.path.isdir(source):
        return {"ok": False, "error": "NOT_A_DIRECTORY", "path": source}
    existing = {}
    if index_path and os.path.exists(index_path):
        doc = json.load(open(index_path, encoding="utf-8"))
        for e in doc.get("sounds", []):
            if e.get("sha256"):
                existing[e["sha256"]] = e.get("id")
            if e.get("path"):
                existing[os.path.abspath(os.path.join(ROOT, e["path"]))] = e.get("id")
    rows, dupes = [], []
    for base, dirs, files in os.walk(source):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for fn in sorted(files):
            if not fn.lower().endswith(AUDIO_EXT):
                continue
            full = os.path.abspath(os.path.join(base, fn))
            sha = _sha(full)
            if sha in existing or full in existing:
                dupes.append({"file": full, "existing_id": existing.get(sha) or existing.get(full)})
                continue
            sid = _slug(fn) + "_" + sha[:6]
            entry = {"id": sid, "path": full, "source": source_name or os.path.basename(source),
                     "license": license_name, "sha256": sha, "bytes": os.path.getsize(full),
                     "duration_s": _duration(full), "tags": [],
                     "description": os.path.splitext(fn)[0].replace("_", " ")}
            rows.append(entry)
    return {"ok": True, "scanned_dir": os.path.abspath(source), "found": len(rows) + len(dupes),
            "new": len(rows), "duplicates": len(dupes), "entries": rows,
            "skipped": dupes, "note": "dry-run: nothing written"}


def apply_import(source, index_path=None, license_name="unknown", source_name=None,
                 copy=False, dry_run=True):
    result = scan(source, index_path, license_name, source_name)
    if not result.get("ok") or dry_run or not result["entries"]:
        return result
    index_path = index_path or os.path.join(ROOT, "library", "index.json")
    doc = json.load(open(index_path, encoding="utf-8"))
    entries = result["entries"]
    if copy:
        snd = os.path.join(ROOT, "library", "sounds")
        os.makedirs(snd, exist_ok=True)
        for e in entries:
            dst = os.path.join(snd, os.path.basename(e["path"]))
            if os.path.abspath(dst) != os.path.abspath(e["path"]) and not os.path.exists(dst):
                shutil.copyfile(e["path"], dst)
            e["path"] = os.path.relpath(dst, ROOT).replace("\\", "/")
    else:
        for e in entries:
            e["path"] = os.path.relpath(e["path"], ROOT).replace("\\", "/")
    backup = index_path + ".bak"
    shutil.copyfile(index_path, backup)
    tmp = index_path + ".tmp"
    doc.setdefault("sounds", []).extend(entries)
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, index_path)
    result.update({"dry_run": False, "index": index_path, "backup": backup,
                   "imported": len(entries), "copied": copy,
                   "note": "commercial use blocked for license=unknown until reviewed"})
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source")
    ap.add_argument("--index", default=None)
    ap.add_argument("--license", default="unknown")
    ap.add_argument("--source-name", default=None)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--copy", action="store_true")
    a = ap.parse_args(argv)
    r = apply_import(a.source, a.index, a.license, a.source_name, a.copy, not a.apply)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
