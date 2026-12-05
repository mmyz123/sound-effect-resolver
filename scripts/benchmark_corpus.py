#!/usr/bin/env python3
"""Manage an external, licence-checked evaluation corpus for retrieval tests.

Nothing is downloaded automatically. Sources must be registered explicitly
with a licence and a sha256; only CC0 / public-domain licences are accepted for
download. The generated CSV supports human scoring, and `run` reports retrieval
top-1/top-3 against the registered queries with the internal golden set clearly
separated from the external corpus.
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import library as LIB  # noqa: E402
import benchmark as BM  # noqa: E402
import procedural_bank as PB  # noqa: E402

SCHEMA = "sfx.corpus.v1"
INDEX = "corpus.json"
ALLOWED = {"cc0", "public_domain", "public domain", "pd"}


def _path(root):
    return os.path.join(root, INDEX)


def _load(root):
    p = _path(root)
    if not os.path.exists(p):
        raise FileNotFoundError("no corpus here: " + p)
    return json.load(open(p, encoding="utf-8"))


def _save(root, doc):
    os.makedirs(root, exist_ok=True)
    p = _path(root)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, p)


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def init(root):
    p = _path(root)
    if os.path.exists(p):
        return {"ok": False, "error": "CORPUS_EXISTS", "path": p}
    _save(root, {"schema": SCHEMA, "sources": [], "entries": [],
                 "note": "download is explicit only; all sources require sha256 + CC0/PD licence"})
    return {"ok": True, "path": p}


def add_source(root, url, license_name, sha256, label=""):
    if license_name.lower() not in ALLOWED:
        return {"ok": False, "error": "LICENSE_NOT_ALLOWED", "license": license_name,
                "allowed": sorted(ALLOWED)}
    if len(sha256) != 64:
        return {"ok": False, "error": "SHA256_REQUIRED", "hint": "provide the full 64 hex digits"}
    doc = _load(root)
    doc["sources"].append({"url": url, "license": license_name,
                           "sha256": sha256.lower(), "label": label or os.path.basename(url)})
    _save(root, doc)
    return {"ok": True, "sources": len(doc["sources"])}


def download(root, timeout=30):
    doc = _load(root)
    if not doc["sources"]:
        return {"ok": False, "error": "NO_SOURCES",
                "hint": "register a source with add-source first"}
    audio_dir = os.path.join(root, "audio")
    os.makedirs(audio_dir, exist_ok=True)
    rows = []
    for s in doc["sources"]:
        name = s["label"] or os.path.basename(s["url"])
        dst = os.path.join(audio_dir, name)
        if os.path.exists(dst) and _sha(dst) == s["sha256"]:
            rows.append({"source": name, "status": "already_present"})
            continue
        try:
            with urllib.request.urlopen(s["url"], timeout=timeout) as r, open(dst + ".part", "wb") as fh:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
            got = _sha(dst + ".part")
            if got != s["sha256"]:
                os.unlink(dst + ".part")
                rows.append({"source": name, "status": "HASH_MISMATCH", "expected": s["sha256"],
                             "got": got})
                continue
            os.replace(dst + ".part", dst)
            rows.append({"source": name, "status": "downloaded", "license": s["license"]})
        except Exception as e:
            if os.path.exists(dst + ".part"):
                os.unlink(dst + ".part")
            rows.append({"source": name, "status": "FAILED", "detail": str(e)[:160]})
    ok = all(r["status"] in ("downloaded", "already_present") for r in rows)
    return {"ok": ok, "downloaded": rows, "audio_dir": audio_dir,
            "note": "explicit download only; licence and hash checked before keeping a file"}


def add_local(root, audio, query, expected_id, license_name="cc0"):
    if license_name.lower() not in ALLOWED:
        return {"ok": False, "error": "LICENSE_NOT_ALLOWED", "license": license_name}
    if not os.path.exists(audio):
        return {"ok": False, "error": "FILE_NOT_FOUND", "path": audio}
    doc = _load(root)
    doc["entries"].append({"audio": os.path.abspath(audio), "query": query,
                           "expected_id": expected_id, "license": license_name,
                           "sha256": _sha(audio)})
    _save(root, doc)
    return {"ok": True, "entries": len(doc["entries"])}


def build(root, out_csv):
    doc = _load(root)
    if not doc["entries"]:
        return {"ok": False, "error": "NO_ENTRIES"}
    os.makedirs(os.path.dirname(os.path.abspath(out_csv)) or ".", exist_ok=True)
    with open(out_csv, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["query", "expected_id", "audio", "license", "retrieved_id",
                    "score_1_5", "notes"])
        for e in doc["entries"]:
            w.writerow([e["query"], e["expected_id"], e["audio"], e["license"], "", "", ""])
    return {"ok": True, "csv": os.path.abspath(out_csv), "rows": len(doc["entries"]),
            "hint": "fill score_1_5 and notes; the first four columns are the ground truth"}


def run(root, library_path=None, bank_path=None):
    doc = _load(root)
    if not doc["entries"]:
        return {"ok": False, "error": "NO_ENTRIES"}
    lib = LIB.load_library(library_path) if library_path else LIB.load_library()
    bank = PB.load_bank(bank_path) if bank_path else PB.load_bank()
    rows = []
    for e in doc["entries"]:
        _entry, _score, ranked = LIB.match_library(lib, e["query"], threshold=0.6)
        lib_ids = [x[0].get("id") for x in ranked]
        be, _bs = PB.best_match(e["query"], threshold=0.6, bank=bank)
        bank_ids = [be["id"]] if be else []
        hit = e["expected_id"]
        rows.append({"query": e["query"], "expected": hit,
                     "library_rank": lib_ids.index(hit) + 1 if hit in lib_ids else None,
                     "bank_rank": bank_ids.index(hit) + 1 if hit in bank_ids else None})
    n = len(rows)
    def acc(key, k):
        return round(sum(1 for r in rows if r[key] is not None and r[key] <= k) / n, 3)
    external = {"count": n, "library_top1": acc("library_rank", 1),
                "library_top3": acc("library_rank", 3),
                "bank_top1": acc("bank_rank", 1), "bank_top3": acc("bank_rank", 3)}
    internal = BM.run(library_path, bank_path)
    return {"ok": True, "external_corpus": external, "rows": rows,
            "internal_golden_set": internal,
            "note": "external corpus is user-registered; internal golden set remains separate"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").add_argument("root")
    p = sub.add_parser("add-source"); p.add_argument("root"); p.add_argument("--url", required=True)
    p.add_argument("--license", required=True); p.add_argument("--sha256", required=True)
    p.add_argument("--label")
    sub.add_parser("download").add_argument("root")
    p = sub.add_parser("add-local"); p.add_argument("root"); p.add_argument("--audio", required=True)
    p.add_argument("--query", required=True); p.add_argument("--expected-id", required=True)
    p.add_argument("--license", default="cc0")
    p = sub.add_parser("build"); p.add_argument("root"); p.add_argument("--out", required=True)
    p = sub.add_parser("run"); p.add_argument("root"); p.add_argument("--library")
    p.add_argument("--bank")
    p = sub.add_parser("status"); p.add_argument("root")
    a = ap.parse_args(argv)
    if a.cmd == "init":
        r = init(a.root)
    elif a.cmd == "add-source":
        r = add_source(a.root, a.url, a.license, a.sha256, a.label)
    elif a.cmd == "download":
        r = download(a.root)
    elif a.cmd == "add-local":
        r = add_local(a.root, a.audio, a.query, a.expected_id, a.license)
    elif a.cmd == "build":
        r = build(a.root, a.out)
    elif a.cmd == "run":
        r = run(a.root, a.library, a.bank)
    else:
        d = _load(a.root)
        r = {"ok": True, "sources": len(d["sources"]), "entries": len(d["entries"]),
             "schema": d["schema"]}
    print(json.dumps(r, ensure_ascii=False, indent=2))
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
