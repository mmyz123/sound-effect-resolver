#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Engine-ready export profiles for a finished sound pack.

Shipping is more than rendering audio: Unity wants 44.1k/16-bit PascalCase,
FMOD and Wwise prefer 48k/24-bit, web wants OGG in kebab-case. This tool takes
a folder, a batch manifest or the library and produces one subfolder per
profile with consistent naming, loudness and an auditable manifest.csv.

  python scripts/export_profiles.py --dir ./ui_pack --out ./ship --profile unity,web
  python scripts/export_profiles.py --manifest ./pack/manifest.csv --out ./ship --profile all
  python scripts/export_profiles.py --library --out ./ship --profile fmod,wwise --lufs -18

ffmpeg + stdlib only.
"""

import argparse
import csv
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import audio_post as AP  # noqa: E402
import inspect_audio as IA  # noqa: E402
import resolve as R  # noqa: E402

# name: (folder, ext, ffmpeg tail, naming function)
PROFILES = {
    "unity": ("Assets/Audio/SFX", "wav",
              ["-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le"], "pascal"),
    "unreal": ("Content/Audio/SFX", "wav",
               ["-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le"], "prefix_s"),
    "fmod": ("SFX", "wav",
             ["-ac", "1", "-ar", "48000", "-c:a", "pcm_s24le"], "snake"),
    "wwise": ("Audio/SFX", "wav",
              ["-ac", "1", "-ar", "48000", "-c:a", "pcm_s24le"], "pascal"),
    "web": ("assets/sfx", "ogg",
            ["-ac", "1", "-ar", "48000", "-c:a", "libvorbis", "-q:a", "5"],
            "kebab"),
    "mobile": ("res/raw", "mp3",
               ["-ac", "1", "-ar", "44100", "-c:a", "libmp3lame", "-q:a", "4"],
               "snake"),
}


def _parts(s):
    stem = os.path.splitext(os.path.basename(s))[0]
    return [p for p in re.split(r"[^a-z0-9\u4e00-\u9fff]+", stem.lower()) if p]


def name_as(s, style):
    p = _parts(s)
    if style == "pascal":
        return "".join(x[:1].upper() + x[1:] for x in p) or "Sound"
    if style == "snake":
        return "_".join(p) or "sound"
    if style == "kebab":
        return "-".join(p) or "sound"
    if style == "prefix_s":
        return "S_" + "".join(x[:1].upper() + x[1:] for x in p)
    raise ValueError("unknown naming style: %s" % style)


def _run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s" % p.stderr.strip()[-400:])


def collect(args):
    items = []
    if args.dir:
        for d in args.dir:
            if os.path.isfile(d):
                items.append({"path": d, "license": None})
            elif os.path.isdir(d):
                for dp, _dn, fn in os.walk(d):
                    for n in fn:
                        if n.lower().endswith((".wav", ".ogg", ".mp3", ".flac")):
                            items.append({"path": os.path.join(dp, n), "license": None})
    if args.manifest:
        with open(args.manifest, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                p = row.get("file") or row.get("path") or row.get("delivered_to")
                if not p:
                    continue
                if not os.path.isabs(p) and args.manifest:
                    p = os.path.join(os.path.dirname(os.path.abspath(args.manifest)), p)
                if os.path.isfile(p):
                    items.append({"path": p, "license": row.get("license"),
                                  "id": row.get("id")})
    if args.library:
        lib = R.load_library(args.library)
        root = os.path.dirname(os.path.abspath(args.library))
        for e in lib.get("sounds", []):
            p = os.path.join(root, e.get("file", ""))
            if os.path.isfile(p):
                items.append({"path": p, "license": e.get("license"),
                              "id": e.get("id")})
    seen, out = set(), []
    for it in items:
        p = os.path.abspath(it["path"])
        if p in seen:
            continue
        seen.add(p)
        out.append(it)
    return out


def export_pack(items, out_root, profiles, ffmpeg="ffmpeg", lufs=None, tp=-1.5):
    os.makedirs(out_root, exist_ok=True)
    rows = []
    for profile in profiles:
        folder, ext, tail, style = PROFILES[profile]
        dest_dir = os.path.join(out_root, profile, folder)
        os.makedirs(dest_dir, exist_ok=True)
        used = set()
        for it in items:
            src = it["path"]
            base = name_as(it.get("id") or src, style)
            name = base
            k = 2
            while name.lower() in used:
                name = "%s_%d" % (base, k)
                k += 1
            used.add(name.lower())
            dst = os.path.join(dest_dir, name + "." + ext)
            if lufs is not None:
                tmp = dst + ".norm.wav"
                AP.normalize(ffmpeg, src, tmp, lufs=lufs, tp=tp)
                _run([ffmpeg, "-y", "-v", "error", "-i", tmp] + tail + [dst])
                os.remove(tmp)
            else:
                _run([ffmpeg, "-y", "-v", "error", "-i", src] + tail + [dst])
            feat = IA.analyze(dst, ffmpeg)
            if it.get("license"):
                try:
                    AP.tag(ffmpeg, dst, license=it["license"],
                           source=it.get("id") or "export_profiles")
                except Exception:
                    pass
            rows.append({
                "profile": profile, "source": src, "output": dst,
                "name": name, "format": ext, "license": it.get("license") or "",
                "duration_ms": feat["duration_ms"], "lufs": feat["lufs"],
                "peak_dbfs": feat["peak_dbfs"],
            })
    manifest = os.path.join(out_root, "export_manifest.csv")
    with open(manifest, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else
                           ["profile", "source", "output"])
        w.writeheader()
        w.writerows(rows)
    return {"out_root": os.path.abspath(out_root), "profiles": profiles,
            "inputs": len(items), "exported": len(rows),
            "manifest": manifest, "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", action="append", default=[])
    ap.add_argument("--manifest")
    ap.add_argument("--library")
    ap.add_argument("--out", required=True)
    ap.add_argument("--profile", default="all",
                    help="comma-separated profile names or 'all'")
    ap.add_argument("--lufs", type=float, default=None)
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    profiles = sorted(PROFILES) if a.profile == "all" else \
        [x.strip() for x in a.profile.split(",") if x.strip()]
    bad = [p for p in profiles if p not in PROFILES]
    if bad:
        print(json.dumps({"ok": False, "error": "unknown profiles: %s" % bad}))
        return 1
    try:
        items = collect(a)
        if not items:
            raise ValueError("no audio inputs found")
        r = export_pack(items, a.out, profiles, a.ffmpeg, a.lufs, a.tp)
        r["ok"] = True
        print(json.dumps(r if a.json else {
            "ok": True, "profiles": profiles, "inputs": r["inputs"],
            "exported": r["exported"], "manifest": r["manifest"],
        }, ensure_ascii=False, indent=2))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
