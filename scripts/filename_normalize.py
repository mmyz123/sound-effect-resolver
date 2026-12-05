#!/usr/bin/env python3
"""Cross-platform filename normalisation with a reversible mapping table."""
import argparse
import hashlib
import json
import os
import re
import shutil
import unicodedata

AUDIO_EXT = {".wav", ".ogg", ".mp3", ".flac", ".aiff", ".aif", ".m4a"}


def _ascii(value):
    return unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")


def normalize(name, mode="slug"):
    stem, ext = os.path.splitext(name)
    if mode == "keep":
        out = stem
    elif mode == "lower":
        out = stem.lower()
    elif mode == "upper":
        out = stem.upper()
    elif mode == "ascii":
        out = _ascii(stem).replace(" ", "_")
        out = re.sub(r"[^A-Za-z0-9_.-]+", "_", out).strip("_")
        if not re.search(r"[A-Za-z0-9]", out):
            out = "snd_" + hashlib.sha1(stem.encode("utf-8")).hexdigest()[:10]
    elif mode == "slug":
        ascii_part = _ascii(stem).lower()
        if re.search(r"[A-Za-z0-9]", ascii_part):
            out = re.sub(r"[^A-Za-z0-9]+", "_", ascii_part).strip("_")
        else:
            out = re.sub(r"[\s\-\.,;!?()\[\]{}'\"“”‘’，。！？；：、]+",
                         "_", stem).strip("_")
    else:
        raise ValueError("unknown mode: " + mode)
    out = re.sub(r"_{2,}", "_", out).strip("._")
    if not out:
        out = "unnamed"
    if len(out) > 80:
        out = out[:80].rstrip("_")
    return out + ext.lower() if ext.lower() in AUDIO_EXT else out + ext


def plan(source, mode="slug", recursive=False, only_audio=True):
    if os.path.isfile(source):
        files = [source]
    else:
        files = []
        for root, dirs, names in os.walk(source):
            if not recursive:
                dirs[:] = []
            for fn in sorted(names):
                if only_audio and os.path.splitext(fn)[1].lower() not in AUDIO_EXT:
                    continue
                files.append(os.path.join(root, fn))
    used, rows, collisions = {}, [], 0
    for path in files:
        base = os.path.basename(path)
        want = normalize(base, mode)
        key = want.lower()
        n = 1
        while key in used:
            n += 1
            collisions += 1
            stem, ext = os.path.splitext(want)
            want = "%s_%d%s" % (stem, n, ext)
            key = want.lower()
        used[key] = path
        rows.append({"from": os.path.basename(path), "to": want,
                     "path": path, "target": os.path.join(os.path.dirname(path), want),
                     "changed": want != base})
    return {"ok": True, "mode": mode, "files": len(files),
            "changed": sum(1 for r in rows if r["changed"]),
            "collisions_resolved": collisions,
            "rows": rows}


def apply(rep, mode="rename", destination=None, map_out=None):
    done, failed = [], []
    for row in rep["rows"]:
        src = row["path"]
        dst = row["target"]
        if destination:
            dst = os.path.join(destination, row["to"])
            os.makedirs(destination, exist_ok=True)
        if not row["changed"] and not destination:
            continue
        if os.path.exists(dst) and os.path.normcase(os.path.abspath(dst)) != \
                os.path.normcase(os.path.abspath(src)):
            failed.append({"from": src, "to": dst, "error": "TARGET_EXISTS"})
            continue
        try:
            if mode == "copy":
                shutil.copy2(src, dst)
            else:
                os.rename(src, dst)
            done.append({"from": row["from"], "to": row["to"]})
        except OSError as exc:
            failed.append({"from": src, "to": dst, "error": str(exc)})
    out = {"ok": not failed, "mode": mode, "applied": len(done),
           "failed": len(failed), "operations": done, "errors": failed,
           "reversible": mode == "rename"}
    if map_out:
        with open(map_out, "w", encoding="utf-8") as f:
            json.dump({"mode": mode, "rows": done}, f, ensure_ascii=False, indent=2)
        out["map"] = os.path.abspath(map_out)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source")
    ap.add_argument("--mode", choices=("slug", "ascii", "lower", "upper", "keep"),
                    default="slug")
    ap.add_argument("--recursive", action="store_true")
    ap.add_argument("--all-files", action="store_true")
    ap.add_argument("--apply", action="store_true", help="perform the rename/copy")
    ap.add_argument("--copy", action="store_true")
    ap.add_argument("--destination")
    ap.add_argument("--map-out")
    a = ap.parse_args(argv)
    rep = plan(a.source, a.mode, a.recursive, not a.all_files)
    if a.apply:
        rep = apply(rep, "copy" if a.copy else "rename", a.destination, a.map_out)
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
