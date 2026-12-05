"""Non-destructive acoustic auto-organiser for audio folders.

Standard CLI: auto_organize.py SOURCE --out DEST [--apply] [--mode copy|move]
              [--recursive] [--ffmpeg ffmpeg]
Default is a dry run: nothing is written unless --apply is passed. Files are
never deleted; duplicates are reported and skipped in the destination.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import inspect_audio as IA  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aif", ".aiff")


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def classify(path, ffmpeg="ffmpeg"):
    f = IA.analyze(path, ffmpeg)
    ms = float(f.get("duration_ms") or 0)
    cen = float(f.get("spectral_centroid_hz") or 0)
    if ms < 150:
        dur = "ultra_short"
    elif ms < 600:
        dur = "short"
    elif ms < 2000:
        dur = "medium"
    else:
        dur = "ambient"
    bright = "dark" if cen < 900 else ("bright" if cen > 3500 else "neutral")
    return {"duration_bucket": dur, "brightness": bright,
            "duration_ms": round(ms, 1), "centroid_hz": round(cen, 1),
            "quality": f.get("quality")}


def scan(source, out, ffmpeg="ffmpeg", recursive=False):
    files = []
    if recursive:
        for base, dirs, names in os.walk(source):
            dirs[:] = [d for d in dirs if os.path.abspath(base) != os.path.abspath(out)]
            for fn in sorted(names):
                if fn.lower().endswith(AUDIO_EXT):
                    files.append(os.path.join(base, fn))
    else:
        files = [os.path.join(source, fn) for fn in sorted(os.listdir(source))
                 if fn.lower().endswith(AUDIO_EXT)
                 and os.path.isfile(os.path.join(source, fn))]
    seen = {}
    rows = []
    for p in files:
        try:
            h = _sha(p)
            info = classify(p, ffmpeg)
        except Exception as e:  # noqa: BLE001
            rows.append({"from": os.path.abspath(p), "status": "UNREADABLE",
                         "error": str(e)[:180]})
            continue
        dupe = seen.get(h)
        rel = os.path.relpath(p, source) if recursive else os.path.basename(p)
        base = os.path.splitext(os.path.basename(rel))[0]
        dest = os.path.join(out, info["duration_bucket"], info["brightness"],
                            base + os.path.splitext(p)[1].lower())
        row = {"from": os.path.abspath(p), "to": os.path.abspath(dest),
               "sha256": h, "duplicate_of": dupe, **info,
               "status": "DUPLICATE" if dupe else "PLANNED"}
        rows.append(row)
        if not dupe:
            seen[h] = os.path.abspath(dest)
    # Resolve destination collisions between differently-named files.
    used = {}
    for r in rows:
        if r.get("status") != "PLANNED":
            continue
        d = r["to"]
        if d.lower() in used:
            stem, ext = os.path.splitext(d)
            k = 2
            while ("%s-%d%s" % (stem, k, ext)).lower() in used:
                k += 1
            r["to"] = "%s-%d%s" % (stem, k, ext)
        used[r["to"].lower()] = r["from"]
    return rows


def apply_plan(rows, mode="copy"):
    counts = {"copied": 0, "moved": 0, "skipped": 0, "failed": 0}
    for r in rows:
        if r.get("status") != "PLANNED":
            counts["skipped"] += 1
            continue
        try:
            os.makedirs(os.path.dirname(r["to"]), exist_ok=True)
            if mode == "move":
                shutil.move(r["from"], r["to"])
                counts["moved"] += 1
                r["status"] = "MOVED"
            else:
                shutil.copy2(r["from"], r["to"])
                counts["copied"] += 1
                r["status"] = "COPIED"
        except Exception as e:  # noqa: BLE001
            counts["failed"] += 1
            r["status"] = "FAILED"
            r["error"] = str(e)[:180]
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source")
    ap.add_argument("--out", required=True)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--mode", default="copy", choices=("copy", "move"))
    ap.add_argument("--recursive", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if not os.path.isdir(a.source):
        print(json.dumps({"ok": False, "error": "NOT_A_DIRECTORY",
                          "path": a.source}, ensure_ascii=False))
        return 1
    rows = scan(os.path.abspath(a.source), os.path.abspath(a.out),
                a.ffmpeg, a.recursive)
    counts = {"planned": sum(1 for r in rows if r.get("status") == "PLANNED"),
              "duplicates": sum(1 for r in rows if r.get("status") == "DUPLICATE"),
              "unreadable": sum(1 for r in rows if r.get("status") == "UNREADABLE")}
    if a.apply:
        counts.update(apply_plan(rows, a.mode))
        os.makedirs(a.out, exist_ok=True)
        with open(os.path.join(a.out, "organize-manifest.json"), "w",
                  encoding="utf-8") as fh:
            json.dump({"schema": "sfx.organize.v1", "source": a.source,
                       "mode": a.mode, "rows": rows},
                      fh, ensure_ascii=False, indent=2, sort_keys=True)
    rep = {"ok": counts.get("failed", 0) == 0, "dry_run": not a.apply,
           "mode": a.mode if a.apply else None, "source": a.source,
           "out": a.out, "counts": counts, "rows": rows[:60]}
    print(json.dumps(rep, ensure_ascii=False))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
