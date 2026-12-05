#!/usr/bin/env python3
"""Read-only consistency lint for a sound library index and its files."""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import library as L  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac")
UNKNOWN_LICENSES = {"", "unknown", "none", "n/a", "?", "null"}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def portability(rel):
    flags = []
    if any(ord(c) > 127 for c in rel):
        flags.append("non_ascii")
    if any(c.isspace() for c in rel):
        flags.append("whitespace")
    if len(rel) > 120:
        flags.append("path_too_long")
    if os.path.isabs(rel):
        flags.append("absolute_path")
    return flags


def _issue(code, severity, detail, fix, **extra):
    row = {"code": code, "severity": severity, "detail": detail, "fix": fix}
    row.update(extra)
    return row


def lint(library_path, check_orphans=True):
    lib = L.load_library(library_path)
    root = os.path.dirname(os.path.abspath(library_path))
    entries = lib.get("sounds", [])
    issues, declared, hashes, rows = [], set(), {}, []
    for e in entries:
        eid = e.get("id") or e.get("file") or "?"
        rel = e.get("file", "")
        if not rel:
            issues.append(_issue("EMPTY_PATH", "error", "entry has no file field",
                                 "remove the entry or set a relative file path", entry=eid))
            rows.append({"id": eid, "status": "INVALID"})
            continue
        path = os.path.join(root, rel)
        declared.add(os.path.normcase(os.path.abspath(path)))
        row = {"id": eid, "file": rel, "status": "OK"}
        if not os.path.isfile(path):
            issues.append(_issue("MISSING_FILE", "error", "indexed file not found: " + rel,
                                 "restore the file or remove the entry", entry=eid, file=rel))
            row["status"] = "MISSING"
            rows.append(row)
            continue
        digest = sha256(path)
        row["sha256"] = digest
        if digest in hashes:
            issues.append(_issue("DUPLICATE_CONTENT", "warning",
                                 "same audio as %s" % hashes[digest],
                                 "keep one entry and alias the other", entry=eid,
                                 duplicate_of=hashes[digest]))
            row["status"] = "DUPLICATE"
        else:
            hashes[digest] = eid
        lic = str(e.get("license", "")).strip().lower()
        if lic in UNKNOWN_LICENSES:
            issues.append(_issue("LICENSE_UNKNOWN", "warning",
                                 "license is missing or unknown: %s" % eid,
                                 "audit with license_audit.py and set an explicit license",
                                 entry=eid))
        for flag in portability(rel):
            issues.append(_issue("PORTABILITY_" + flag.upper(), "warning",
                                 "%s on %s" % (flag, rel),
                                 "rename to short lower-case ascii relative paths",
                                 entry=eid, file=rel))
        if e.get("duration") is None:
            issues.append(_issue("DURATION_MISSING", "warning",
                                 "duration not declared: %s" % eid,
                                 "inspect with inspect_audio.py and update the index",
                                 entry=eid))
        rows.append(row)

    orphans = []
    if check_orphans and os.path.isdir(root):
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for fn in files:
                if not fn.lower().endswith(AUDIO_EXT):
                    continue
                p = os.path.join(dirpath, fn)
                if os.path.normcase(os.path.abspath(p)) not in declared:
                    orphans.append(os.path.relpath(p, root).replace("\\", "/"))
    if orphans:
        issues.append(_issue("ORPHAN_FILES", "warning",
                             "%d audio files are not referenced by the index" % len(orphans),
                             "index them with build_index.py or remove them",
                             files=orphans[:50]))

    errors = sum(1 for i in issues if i["severity"] == "error")
    warnings = len(issues) - errors
    return {"ok": errors == 0,
            "verdict": "FAIL" if errors else "WARN" if warnings else "PASS",
            "library": os.path.abspath(library_path),
            "summary": {"entries": len(entries), "hashed_files": len(hashes),
                        "orphans": len(orphans), "errors": errors,
                        "warnings": warnings, "issues": len(issues)},
            "issues": issues, "entries": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("library", help="path to index.json")
    ap.add_argument("--no-orphans", action="store_true")
    ap.add_argument("--json-out")
    a = ap.parse_args(argv)
    rep = lint(a.library, check_orphans=not a.no_orphans)
    if a.json_out:
        with open(a.json_out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
