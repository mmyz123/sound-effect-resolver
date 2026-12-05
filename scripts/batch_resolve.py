#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Resolve many sound requirements in one pass and export a self-describing pack.

An agent usually needs a whole set of cues (a UI kit, a game pack, a notification
set), not one file at a time. This script feeds a list of intents through the
same library-first -> procedural-bank -> generation pipeline as resolve.py and
delivers a folder with:

    <out>/<slug>.wav         one rendered clip per requirement
    <out>/manifest.csv       query, source, id, license, provider, file
    <out>/batch_report.json  success/failure detail for CI or an agent

Input forms (all may be combined):
    batch_resolve.py queries.txt
    batch_resolve.py queries.jsonl
    batch_resolve.py queries.json          # ["ui click", {"query":"...","id":"..."}]
    batch_resolve.py "ui click" "error buzz"
    batch_resolve.py --preset mobile_ui

Every item may be a plain string or an object with `query` plus optional `id`.
Use --tag to stamp license/source/id into every delivered file.
"""

import argparse
import csv
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import resolve as R  # noqa: E402

PRESETS = {
    "mobile_ui": [
        "ui click confirm", "ui click soft", "ui hover tick", "ui toggle on",
        "ui toggle off", "ui success chime", "ui error buzz", "ui warning",
        "ui message notification", "ui timer done",
    ],
    "game_actions": [
        "game coin pickup", "game power up", "game laser zap", "game jump",
        "game level up", "impact hit punch", "impact explosion",
        "whoosh transition up", "8 bit jump", "footstep soft",
    ],
    "alerts": [
        "ui timer done", "ui calendar reminder", "ui alarm short",
        "ui alarm pulse", "ui warning", "ui critical alert", "ui low battery",
        "ui message notification",
    ],
    "ambience": [
        "rain ambience", "wind ambience", "fire crackle", "forest ambience",
        "city ambience", "water stream", "night ambience",
    ],
}


def read_queries(inputs, presets):
    items = []
    for name in presets:
        key = name.lower()
        if key not in PRESETS:
            raise ValueError("unknown preset %s (choose from %s)" %
                             (key, ", ".join(PRESETS)))
        items.extend(PRESETS[key])
    for token in inputs:
        if not os.path.isfile(token):
            items.append(token)
            continue
        ext = os.path.splitext(token)[1].lower()
        with open(token, encoding="utf-8") as f:
            if ext == ".json":
                data = json.load(f)
                if isinstance(data, dict):
                    data = data.get("queries") or data.get("items") or []
                if not isinstance(data, list):
                    raise ValueError("%s must contain a list" % token)
                items.extend(data)
            elif ext == ".jsonl":
                for line in f:
                    line = line.strip()
                    if line:
                        items.append(json.loads(line))
            else:
                items.extend(line.strip() for line in f if line.strip()
                             and not line.startswith("#"))
    out = []
    for item in items:
        if isinstance(item, str):
            out.append({"query": item})
        elif isinstance(item, dict) and item.get("query"):
            out.append(dict(item))
        else:
            raise ValueError("invalid query item: %r" % (item,))
    if not out:
        raise ValueError("no queries supplied")
    return out


def _safe_name(query, wanted=None):
    base = R.slugify(wanted or query)
    return base[:80]


def _ext_of(path):
    ext = os.path.splitext(path or "")[1].lower()
    return ext if ext in (".wav", ".ogg", ".mp3", ".flac") else ".wav"


def batch(items, out_dir, library, commercial, duration, provider,
          use_bank, realistic, write_back, tag_delivery, ffmpeg):
    os.makedirs(out_dir, exist_ok=True)
    used = {}
    rows = []
    failures = []
    for item in items:
        query = item["query"]
        try:
            # Let resolve decide the filename after it knows the source format.
            probe = R.resolve(query, library, commercial, duration, None,
                              provider, not write_back, use_bank=use_bank,
                              realistic=realistic)
            ext = _ext_of(probe.get("path"))
            stem = _safe_name(query, item.get("id"))
            n = used.get(stem, 0) + 1
            used[stem] = n
            if n > 1:
                stem = "%s_%d" % (stem, n)
            dest = os.path.join(out_dir, stem + ext)
            if probe.get("path") and os.path.exists(probe["path"]):
                shutil.copy(probe["path"], dest)
            result = dict(probe)
            result["file"] = os.path.abspath(dest)
            if tag_delivery and os.path.exists(dest):
                import audio_post as AP
                AP.tag(ffmpeg, dest, dest, license=result.get("license"),
                       source=result.get("source"), sid=result.get("id"))
            rows.append({
                "query": query, "id": result.get("id"), "source": result.get("source"),
                "license": result.get("license"), "provider": result.get("provider"),
                "score": result.get("score"), "file": result["file"],
                "status": "ok",
            })
        except Exception as e:  # noqa: BLE001 - one bad cue must not kill the pack
            failures.append({"query": query, "status": "error", "error": str(e)})
            rows.append({"query": query, "id": item.get("id"), "source": None,
                         "license": None, "provider": None, "score": None,
                         "file": None, "status": "error", "error": str(e)})

    mpath = os.path.join(out_dir, "manifest.csv")
    with open(mpath, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["query", "id", "source", "license", "provider", "score",
                    "file", "status", "error"])
        for r in rows:
            w.writerow([r["query"], r["id"], r["source"], r["license"],
                        r["provider"], r["score"], r["file"], r["status"],
                        r.get("error", "")])
    rpath = os.path.join(out_dir, "batch_report.json")
    report = {
        "total": len(rows),
        "ok": len(rows) - len(failures),
        "failed": len(failures),
        "out_dir": os.path.abspath(out_dir),
        "manifest": os.path.abspath(mpath),
        "failures": failures,
        "items": rows,
    }
    with open(rpath, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description="Batch-resolve requirements into a sound pack.")
    ap.add_argument("inputs", nargs="*", help="txt/json/jsonl files or inline queries")
    ap.add_argument("--preset", action="append", default=[],
                    choices=list(PRESETS), help="Built-in cue set (repeatable)")
    ap.add_argument("--out-dir", default=None, help="Pack directory (default: ./sfx_pack)")
    ap.add_argument("--library", default=R.DEFAULT_LIBRARY)
    ap.add_argument("--commercial", action="store_true")
    ap.add_argument("--duration", type=float, default=5.0)
    ap.add_argument("--provider", default="auto")
    ap.add_argument("--no-bank", action="store_true")
    ap.add_argument("--realistic", action="store_true")
    ap.add_argument("--no-write-back", action="store_true")
    ap.add_argument("--tag", action="store_true",
                    help="Write license/source/id metadata into delivered files")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)

    try:
        items = read_queries(args.inputs, args.preset)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 2

    from generate import needs_realistic
    realistic = args.realistic or any(needs_realistic(i["query"]) for i in items)
    report = batch(items, args.out_dir or "sfx_pack", args.library,
                   args.commercial, args.duration, args.provider,
                   not args.no_bank, realistic, not args.no_write_back,
                   args.tag, args.ffmpeg)
    summary = {k: report[k] for k in ("total", "ok", "failed", "out_dir", "manifest")}
    print(json.dumps(summary, ensure_ascii=False))
    return 1 if report["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
