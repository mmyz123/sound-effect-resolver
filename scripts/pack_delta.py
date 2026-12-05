#!/usr/bin/env python3
"""Diff two delivered packs by content hash and emit an incremental manifest."""
import argparse
import csv
import hashlib
import json
import os
import shutil

SKIP = {".build-cache.json", "build.json", "manifest.csv", "manifest.sha256",
        ".DS_Store", "Thumbs.db"}
AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan(root):
    out = {}
    if not os.path.isdir(root):
        return out
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in files:
            if fn in SKIP:
                continue
            p = os.path.join(dirpath, fn)
            rel = os.path.relpath(p, root).replace("\\", "/")
            out[rel] = sha256(p)
    return out


def diff(old_root, new_root):
    old, new = scan(old_root), scan(new_root)
    added = [p for p in new if p not in old]
    removed = [p for p in old if p not in new]
    changed = [p for p in new if p in old and new[p] != old[p]]
    unchanged = [p for p in new if p in old and new[p] == old[p]]
    audio_only = [p for p in changed if p.lower().endswith(AUDIO_EXT)]
    return {"ok": True, "old": os.path.abspath(old_root),
            "new": os.path.abspath(new_root),
            "summary": {"old_files": len(old), "new_files": len(new),
                        "added": len(added), "removed": len(removed),
                        "changed": len(changed), "unchanged": len(unchanged),
                        "changed_audio": len(audio_only)},
            "added": sorted(added), "removed": sorted(removed),
            "changed": sorted(changed), "unchanged": sorted(unchanged),
            "changed_audio": sorted(audio_only)}


def emit(rep, out_dir, manifest=None, copy_removed=False):
    os.makedirs(out_dir, exist_ok=True)
    files = rep["added"] + rep["changed"]
    done, failed = [], []
    for rel in files:
        src = os.path.join(rep["new"], rel)
        dst = os.path.join(out_dir, rel)
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            done.append(rel)
        except OSError as exc:
            failed.append({"file": rel, "error": str(exc)})
    if copy_removed:
        for rel in rep["removed"]:
            with open(os.path.join(out_dir, "__REMOVED__.txt"), "a", encoding="utf-8") as f:
                f.write(rel + "\n")
    out = {"ok": not failed, "copied": len(done), "failed": len(failed),
           "errors": failed, "out": os.path.abspath(out_dir)}
    if manifest:
        with open(manifest, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["action", "path"])
            for rel in rep["added"]:
                w.writerow(["added", rel])
            for rel in rep["changed"]:
                w.writerow(["changed", rel])
            for rel in rep["removed"]:
                w.writerow(["removed", rel])
        out["manifest"] = os.path.abspath(manifest)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("old")
    ap.add_argument("new")
    ap.add_argument("--emit", help="directory to receive added+changed files")
    ap.add_argument("--manifest", help="CSV action manifest")
    ap.add_argument("--json-out")
    a = ap.parse_args(argv)
    rep = diff(a.old, a.new)
    if a.emit:
        rep["emission"] = emit(rep, a.emit, a.manifest)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
