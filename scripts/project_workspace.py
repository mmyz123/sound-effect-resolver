#!/usr/bin/env python3
"""Versioned sound-design workspace with transactional writes and undo.

A .sfxproj file records entries (design -> audio -> provenance -> approval),
snapshots for rollback, and a one-step undo. Every mutation is copy-on-write:
the previous file is preserved before replacement and restored on failure.
Nothing outside the chosen workspace directory is ever touched.
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import os
import sys

SCHEMA = "sfx.workspace.v1"
PROJ = ".sfxproj"
HIST = ".sfxproj.history"


def _now():
    fixed = os.environ.get("SFX_FIXED_TIME")
    return fixed or datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _paths(root):
    return os.path.join(root, PROJ), os.path.join(root, HIST)


def _load(root, required=True):
    p, _ = _paths(root)
    if not os.path.exists(p):
        if required:
            raise FileNotFoundError("no workspace here: " + p)
        return None
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


@contextlib.contextmanager
def transaction(path):
    """Restore the previous bytes if the wrapped mutation raises."""
    backup = None
    if os.path.exists(path):
        with open(path, "rb") as fh:
            backup = fh.read()
    try:
        yield
    except BaseException:
        if backup is not None:
            tmp = path + ".rollback"
            with open(tmp, "wb") as fh:
                fh.write(backup)
            os.replace(tmp, path)
        raise


def _write(path, doc):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def init(root, name=None):
    p, hdir = _paths(root)
    if os.path.exists(p):
        return {"ok": False, "error": "WORKSPACE_EXISTS", "path": p}
    doc = {"schema": SCHEMA, "name": name or os.path.basename(os.path.abspath(root)),
           "created": _now(), "updated": _now(), "entries": [], "snapshots": [],
           "undo": None}
    os.makedirs(root, exist_ok=True)
    os.makedirs(hdir, exist_ok=True)
    _write(p, doc)
    return {"ok": True, "path": p, "name": doc["name"]}


def _snapshot_doc(doc, label):
    sid = "snap-%04d" % (len(doc.get("snapshots", [])) + 1)
    return sid, {"id": sid, "label": label, "at": _now(),
                 "entries": json.loads(json.dumps(doc["entries"]))}


def snapshot(root, label=""):
    p, hdir = _paths(root)
    doc = _load(root)
    sid, snap = _snapshot_doc(doc, label)
    with transaction(p):
        _write(os.path.join(hdir, sid + ".json"), snap)
        doc["snapshots"].append({k: snap[k] for k in ("id", "label", "at")})
        doc["updated"] = _now()
        _write(p, doc)
    return {"ok": True, "snapshot": sid, "entries": len(snap["entries"])}


def add(root, entry):
    """entry: {id, audio?, seds?, source?, license?, approved?, tags?}"""
    p, _ = _paths(root)
    doc = _load(root)
    eid = entry.get("id")
    if not eid:
        return {"ok": False, "error": "ID_REQUIRED"}
    if any(e["id"] == eid for e in doc["entries"]):
        return {"ok": False, "error": "ENTRY_EXISTS", "id": eid}
    record = {"id": eid, "added": _now(), "approved": bool(entry.get("approved", False)),
              "source": entry.get("source", ""), "license": entry.get("license", "unknown"),
              "tags": list(entry.get("tags", []))}
    for key in ("audio", "seds", "design"):
        value = entry.get(key)
        if not value:
            continue
        ap = os.path.abspath(value)
        if not os.path.exists(ap):
            return {"ok": False, "error": "FILE_NOT_FOUND", "path": ap}
        record[key] = os.path.relpath(ap, os.path.abspath(root))
        record[key + "_sha256"] = _sha(ap)
    with transaction(p):
        sid, snap = _snapshot_doc(doc, "before add " + eid)
        _write(os.path.join(_paths(root)[1], sid + ".json"), snap)
        doc["snapshots"].append({k: snap[k] for k in ("id", "label", "at")})
        doc["undo"] = json.loads(json.dumps(doc["entries"]))
        doc["entries"].append(record)
        doc["updated"] = _now()
        _write(p, doc)
    return {"ok": True, "entry": record}


def status(root):
    doc = _load(root)
    total = len(doc["entries"])
    approved = sum(1 for e in doc["entries"] if e.get("approved"))
    return {"ok": True, "workspace": root, "name": doc["name"],
            "schema": doc["schema"], "created": doc["created"], "updated": doc["updated"],
            "entries": total, "approved": approved, "pending": total - approved,
            "snapshots": [s["id"] for s in doc["snapshots"]],
            "can_undo": doc.get("undo") is not None}


def verify(root):
    doc = _load(root)
    issues = []
    for e in doc["entries"]:
        for key in ("audio", "seds", "design"):
            rel = e.get(key)
            if not rel:
                continue
            full = os.path.join(root, rel)
            if not os.path.exists(full):
                issues.append({"id": e["id"], "file": rel, "problem": "MISSING"})
            elif e.get(key + "_sha256") and _sha(full) != e[key + "_sha256"]:
                issues.append({"id": e["id"], "file": rel, "problem": "CHANGED"})
    return {"ok": not issues, "entries": len(doc["entries"]),
            "checked": sum(1 for e in doc["entries"] for k in ("audio", "seds", "design") if e.get(k)),
            "issues": issues}


def diff(root, snapshot_id=None):
    doc = _load(root)
    _, hdir = _paths(root)
    if snapshot_id:
        sp = os.path.join(hdir, snapshot_id + ".json")
        if not os.path.exists(sp):
            return {"ok": False, "error": "SNAPSHOT_NOT_FOUND", "id": snapshot_id}
        old = json.load(open(sp, encoding="utf-8"))["entries"]
    else:
        old = doc.get("undo") or []
    a = {e["id"]: e for e in old}
    b = {e["id"]: e for e in doc["entries"]}
    changed = [k for k in a.keys() & b.keys() if a[k] != b[k]]
    return {"ok": True, "base": snapshot_id or "undo",
            "added": sorted(b.keys() - a.keys()), "removed": sorted(a.keys() - b.keys()),
            "changed": sorted(changed)}


def rollback(root, snapshot_id, apply=False):
    doc = _load(root)
    _, hdir = _paths(root)
    sp = os.path.join(hdir, snapshot_id + ".json")
    if not os.path.exists(sp):
        return {"ok": False, "error": "SNAPSHOT_NOT_FOUND", "id": snapshot_id}
    snap = json.load(open(sp, encoding="utf-8"))
    plan = diff(root, snapshot_id)
    plan = {"will_remove": plan["added"], "will_restore": plan["removed"],
            "will_change": plan["changed"]}
    if not apply:
        return {"ok": True, "dry_run": True, "plan": plan,
                "hint": "add --apply to restore entries"}
    p, _ = _paths(root)
    with transaction(p):
        doc["undo"] = json.loads(json.dumps(doc["entries"]))
        doc["entries"] = snap["entries"]
        doc["updated"] = _now()
        _write(p, doc)
    return {"ok": True, "dry_run": False, "restored": len(snap["entries"]),
            "undo_available": True}


def undo(root, apply=False):
    doc = _load(root)
    if doc.get("undo") is None:
        return {"ok": False, "error": "NOTHING_TO_UNDO"}
    plan = diff(root)
    plan = {"will_remove": plan["added"], "will_restore": plan["removed"],
            "will_change": plan["changed"]}
    if not apply:
        return {"ok": True, "dry_run": True, "plan": plan,
                "hint": "add --apply to undo the last mutation"}
    p, _ = _paths(root)
    with transaction(p):
        current = json.loads(json.dumps(doc["entries"]))
        doc["entries"] = doc["undo"]
        doc["undo"] = current
        doc["updated"] = _now()
        _write(p, doc)
    return {"ok": True, "dry_run": False, "entries": len(doc["entries"]),
            "redo_available": True}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init"); p.add_argument("root"); p.add_argument("--name")
    p = sub.add_parser("add"); p.add_argument("root"); p.add_argument("--id", required=True)
    p.add_argument("--audio"); p.add_argument("--seds"); p.add_argument("--design")
    p.add_argument("--source"); p.add_argument("--license"); p.add_argument("--approve", action="store_true")
    p.add_argument("--tag", action="append", default=[])
    for cmd in ("status", "verify"):
        sub.add_parser(cmd).add_argument("root")
    p = sub.add_parser("snapshot"); p.add_argument("root"); p.add_argument("--label", default="")
    p = sub.add_parser("diff"); p.add_argument("root"); p.add_argument("--snapshot")
    p = sub.add_parser("rollback"); p.add_argument("root"); p.add_argument("--snapshot", required=True)
    p.add_argument("--apply", action="store_true")
    p = sub.add_parser("undo"); p.add_argument("root"); p.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    r = {"init": lambda: init(a.root, a.name),
         "add": lambda: add(a.root, {"id": a.id, "audio": a.audio, "seds": a.seds,
                                     "design": a.design, "source": a.source, "license": a.license,
                                     "approved": a.approve, "tags": a.tag}),
         "status": lambda: status(a.root), "verify": lambda: verify(a.root),
         "snapshot": lambda: snapshot(a.root, a.label),
         "diff": lambda: diff(a.root, a.snapshot),
         "rollback": lambda: rollback(a.root, a.snapshot, a.apply),
         "undo": lambda: undo(a.root, a.apply)}[a.cmd]()
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
