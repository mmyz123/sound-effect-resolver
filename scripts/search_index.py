#!/usr/bin/env python3
"""Persistent acoustic index for audio-query search with incremental rebuild."""
import argparse
import hashlib
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import audio_search as AS  # noqa: E402
import library as L  # noqa: E402
import procedural_bank as PB  # noqa: E402

VERSION = 1
AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(library_path, with_bank, dirs):
    targets = []
    if dirs:
        for d in dirs:
            for root, _sub, files in os.walk(d):
                for fn in sorted(files):
                    if fn.lower().endswith(AUDIO_EXT):
                        targets.append((fn, os.path.join(root, fn)))
    if library_path:
        lib = L.load_library(library_path)
        base = os.path.dirname(os.path.abspath(library_path))
        for e in lib.get("sounds", []):
            p = os.path.join(base, e.get("file", ""))
            if os.path.isfile(p):
                targets.append((e.get("id", e.get("file")), p))
    bank_tmp = None
    if with_bank:
        bank_tmp = tempfile.mkdtemp(prefix="sfx_search_index_")
        for e in PB.load_bank().get("entries", []):
            p = os.path.join(bank_tmp, e["id"] + ".wav")
            try:
                PB.render_wav(e, p)
                targets.append(("bank:" + e["id"], p))
            except Exception:  # noqa: BLE001
                pass
    return targets, bank_tmp


def load_index(path):
    if not os.path.isfile(path):
        return {"version": VERSION, "entries": []}
    try:
        doc = json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"version": VERSION, "entries": []}
    if doc.get("version") != VERSION:
        return {"version": VERSION, "entries": []}
    return doc


def build(ffmpeg, index_path, library_path=None, with_bank=False, dirs=None,
          force=False):
    targets, tmp = collect(library_path, with_bank, dirs or [])
    old = load_index(index_path)
    known = {e["label"]: e for e in old.get("entries", [])}
    entries, reused, computed, failed = [], 0, 0, []
    try:
        for label, path in targets:
            try:
                digest = sha256(path)
            except OSError as exc:
                failed.append({"label": label, "error": str(exc)})
                continue
            prior = known.get(label)
            if prior and prior.get("sha256") == digest and not force:
                entries.append(prior)
                reused += 1
                continue
            try:
                vec = AS.features(ffmpeg, path)
            except Exception as exc:  # noqa: BLE001
                failed.append({"label": label, "error": str(exc)})
                continue
            entries.append({"label": label, "file": os.path.abspath(path),
                            "sha256": digest, "vector": [round(float(v), 6) for v in vec]})
            computed += 1
    finally:
        if tmp:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
    doc = {"version": VERSION, "entries": entries,
           "dimensions": len(entries[0]["vector"]) if entries else 0}
    parent = os.path.dirname(os.path.abspath(index_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    return {"ok": True, "index": os.path.abspath(index_path),
            "targets": len(targets), "indexed": len(entries),
            "reused": reused, "computed": computed,
            "failed": len(failed), "failures": failed[:20],
            "bytes": os.path.getsize(index_path)}


def query(ffmpeg, index_path, reference, limit=10, with_explain=True):
    doc = load_index(index_path)
    if not doc.get("entries"):
        return {"ok": False, "error": "EMPTY_INDEX",
                "hint": "build the index first with the build command"}
    ref = AS.features(ffmpeg, reference)
    rows = []
    for e in doc["entries"]:
        vec = AS.np.asarray(e["vector"], dtype=AS.np.float64)
        row = {"label": e["label"], "score": round(AS.similarity(ref, vec), 4)}
        if e.get("file"):
            row["file"] = e["file"]
        if with_explain:
            row["why"] = AS.explain(ref, vec)
        rows.append(row)
    rows.sort(key=lambda r: r["score"], reverse=True)
    return {"ok": True, "reference": os.path.abspath(reference),
            "scanned": len(rows), "count": min(limit, len(rows)),
            "results": rows[:limit]}


def status(index_path):
    doc = load_index(index_path)
    entries = doc.get("entries", [])
    stale = []
    for e in entries:
        p = e.get("file")
        if p and os.path.isfile(p):
            try:
                if sha256(p) != e.get("sha256"):
                    stale.append(e["label"])
            except OSError:
                stale.append(e["label"])
    return {"ok": True, "index": os.path.abspath(index_path),
            "exists": os.path.isfile(index_path),
            "version": doc.get("version"), "entries": len(entries),
            "dimensions": doc.get("dimensions", 0),
            "stale": len(stale), "stale_labels": stale[:20],
            "hint": "run build to refresh" if stale else "index is current"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--index", default=os.path.join(HERE, "..", "library", ".search-index.json"))
    b.add_argument("--library")
    b.add_argument("--bank", action="store_true")
    b.add_argument("--dir", action="append", default=[])
    b.add_argument("--ffmpeg", default="ffmpeg")
    b.add_argument("--force", action="store_true")
    b.add_argument("--out")
    q = sub.add_parser("query")
    q.add_argument("reference")
    q.add_argument("--index", default=os.path.join(HERE, "..", "library", ".search-index.json"))
    q.add_argument("--ffmpeg", default="ffmpeg")
    q.add_argument("--limit", type=int, default=10)
    q.add_argument("--no-explain", action="store_true")
    q.add_argument("--out")
    s = sub.add_parser("status")
    s.add_argument("--index", default=os.path.join(HERE, "..", "library", ".search-index.json"))
    s.add_argument("--out")
    a = ap.parse_args(argv)
    if a.cmd == "build":
        rep = build(a.ffmpeg, a.index, a.library, a.bank, a.dir, a.force)
    elif a.cmd == "query":
        rep = query(a.ffmpeg, a.index, a.reference, a.limit, not a.no_explain)
    else:
        rep = status(a.index)
    if getattr(a, "out", None):
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
