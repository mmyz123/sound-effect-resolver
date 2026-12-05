#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Incremental acoustic index maintenance with orphan detection.

search_index.build already skips unchanged files by hash. This module adds the
missing half of index hygiene: after files are moved or deleted, find orphan
entries (indexed path no longer exists), stale entries (hash changed) and
missing entries (on-disk audio not in the index), then emit a prune/patch plan
that search_index can apply without a full rebuild.

  python scripts/index_maintenance.py audit --index library/.search-index.json --dir library
  python scripts/index_maintenance.py plan --index library/.search-index.json --dir library --out plan.json

numpy is not required; ffmpeg optional. stdlib only.
"""

import argparse
import hashlib
import json
import os
import sys

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aac", ".aif", ".aiff")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _entries(doc):
    """Return list of (path, record-hash) from an index document."""
    out = []
    for e in (doc.get("entries") or []):
        if isinstance(e, dict):
            p = e.get("path") or e.get("file") or ""
            h = e.get("sha256") or e.get("hash") or ""
        else:
            p, h = str(e), ""
        out.append((p, h))
    return out


def _on_disk(dirs):
    found = {}
    for d in dirs or []:
        if os.path.isfile(d):
            found[os.path.abspath(d)] = None
            continue
        for root, _sub, names in os.walk(d):
            for fn in names:
                if fn.lower().endswith(AUDIO_EXT):
                    p = os.path.abspath(os.path.join(root, fn))
                    found[p] = None
    return found


def audit(index_path, dirs=None, compute_hash=False):
    if not os.path.isfile(index_path):
        return {"ok": False, "error": "NO_INDEX", "path": os.path.abspath(index_path)}
    with open(index_path, encoding="utf-8") as f:
        doc = json.load(f)
    entries = _entries(doc)
    indexed = {os.path.abspath(p): h for p, h in entries}
    disk = _on_disk(dirs or [])
    orphans, stale, missing = [], [], []
    for p, h in indexed.items():
        if not os.path.isfile(p):
            orphans.append(p)
        elif h and compute_hash and sha256(p) != h:
            stale.append(p)
    for p in disk:
        if p not in indexed:
            missing.append(p)
    return {
        "ok": True, "index": os.path.abspath(index_path),
        "indexed": len(indexed), "on_disk": len(disk),
        "orphans": sorted(orphans), "stale": sorted(stale),
        "missing": sorted(missing),
        "clean": not (orphans or stale or missing),
    }


def plan(index_path, dirs=None):
    rep = audit(index_path, dirs, compute_hash=True)
    if not rep.get("ok"):
        return rep
    actions = [{"action": "remove", "path": p, "reason": "orphan"}
               for p in rep["orphans"]]
    actions += [{"action": "rehash", "path": p, "reason": "content changed"}
                for p in rep["stale"]]
    actions += [{"action": "add", "path": p, "reason": "new on disk"}
                for p in rep["missing"]]
    return {"ok": True, "index": rep["index"], "actions": actions,
            "count": len(actions),
            "note": "apply by running search_index build with --force, or patch entries manually"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    for cmd in ("audit", "plan"):
        p = sub.add_parser(cmd)
        p.add_argument("--index", required=True)
        p.add_argument("--dir", action="append", default=[])
        if cmd == "audit":
            p.add_argument("--verify-hash", action="store_true")
        p.add_argument("--out")
    args = ap.parse_args(argv)
    if args.cmd == "audit":
        rep = audit(args.index, args.dir, args.verify_hash)
    elif args.cmd == "plan":
        rep = plan(args.index, args.dir)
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
