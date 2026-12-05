#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Infer scene tags from the audio itself and register clips into the library.

Dropping a pack of WAVs into a folder should not require hand-writing tags for
every file. This tool measures each clip (the same acoustic features the
resolver already uses), maps them to scene tags and keywords with a confidence
score, detects duplicates against the existing library, and — with --apply —
adds entries to index.json so they become immediately searchable.

  python scripts/auto_tag.py click.wav --id ui_soft_click --json
  python scripts/auto_tag.py --scan-dir ./new_pack --apply --license commercial_safe

No ML dependencies; ffmpeg + stdlib only.
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402
import resolve as R  # noqa: E402

# tag -> (scene tag, keyword list, confidence weight)
_RULES = [
    ("percussive_short", lambda f: f["attack_ms"] < 20 and f["duration_ms"] <= 250,
     ["ui", "click"], ["click", "tap", "点击"], 0.95),
    ("percussive_mid", lambda f: f["attack_ms"] < 20 and 250 < f["duration_ms"] < 900,
     ["impact", "hit"], ["hit", "strike", "撞击"], 0.85),
    ("boomy", lambda f: f["bands"].get("sub_0_120", 0) > 0.30,
     ["impact", "low"], ["boom", "bass", "low", "低沉"], 0.80),
    ("bright_tonal", lambda f: "tonal" in f["descriptors"] and
     f["spectral_centroid_hz"] > 2200 and f["duration_ms"] >= 120,
     ["chime", "alert"], ["chime", "bell", "notification", "提示"], 0.80),
    ("tonal_melodic", lambda f: "tonal" in f["descriptors"] and
     f["duration_ms"] >= 300,
     ["musical", "chime"], ["tone", "note", "melody", "音符"], 0.65),
    ("noisy_long", lambda f: "noisy" in f["descriptors"] and f["duration_ms"] >= 700,
     ["ambience", "noise"], ["ambience", "noise", "hiss", "环境"], 0.85),
    ("airy_noise", lambda f: f["bands"].get("air_6k_plus", 0) > 0.15,
     ["ambience", "air"], ["air", "wind", "风"], 0.60),
    ("sustained", lambda f: "sustained" in f["descriptors"],
     ["ambience", "sustain"], ["sustain", "long", "持续"], 0.55),
    ("very_short", lambda f: f["duration_ms"] < 80,
     ["ui", "tick"], ["tick", "blip", "短"], 0.70),
    ("dark", lambda f: "dark" in f["descriptors"],
     ["dark"], ["dark", "muffled", "闷"], 0.50),
    ("bright", lambda f: "bright" in f["descriptors"],
     ["bright"], ["bright", "crisp", "清脆"], 0.50),
]


def infer(file, ffmpeg="ffmpeg"):
    """Return {tags, keywords, prompt, confidence, features, warnings}."""
    f = IA.analyze(file, ffmpeg)
    # A short transient is a one-shot even if its spectrum is noise-like.
    # Without this guard a bright UI click gets mislabeled as wind/ambience.
    short_transient = (f["attack_ms"] < 20 and f["duration_ms"] <= 250)
    tags, keywords, hits = [], [], []
    for name, pred, t, k, conf in _RULES:
        if short_transient and name in ("noisy_long", "airy_noise", "sustained",
                                        "tonal_melodic"):
            continue
        try:
            matched = bool(pred(f))
        except Exception:
            matched = False
        if matched:
            hits.append({"rule": name, "confidence": conf})
            for x in t:
                if x not in tags:
                    tags.append(x)
            for x in k:
                if x not in keywords:
                    keywords.append(x)
    if not tags:
        tags, keywords = ["ui"], ["sound", "effect"]
    # A compact English prompt keeps semantic search working for auto-tagged
    # clips too (the hash embedding reads prompt + tags + keywords).
    prompt = "%s sound effect, %s, %.0f ms" % (
        ", ".join(tags[:3]), " and ".join(f["descriptors"][:2]),
        f["duration_ms"])
    warnings = list(f["flags"])
    return {"file": os.path.abspath(file), "tags": tags, "keywords": keywords,
            "prompt": prompt, "confidence": round(
                sum(h["confidence"] for h in hits) / max(1, len(hits)), 3),
            "rules": hits, "warnings": warnings, "features": f}


def _register(library_path, file, entry_id, info, license_name, source,
              ffmpeg="ffmpeg", dedupe=True):
    lib = json.load(open(library_path, encoding="utf-8"))
    existing = {e.get("id"): e for e in lib.get("sounds", [])}
    if entry_id in existing:
        return {"ok": False, "reason": "id_exists", "id": entry_id}
    abs_file = os.path.abspath(file)
    if dedupe:
        import dedupe as D
        fp = D.fingerprint(file, ffmpeg)["hashes"]
        for e in lib.get("sounds", []):
            p = os.path.join(os.path.dirname(os.path.abspath(library_path)),
                             e.get("file", ""))
            if not os.path.isfile(p):
                continue
            try:
                sim = D.similarity(fp, D.fingerprint(p, ffmpeg)["hashes"])
            except Exception:
                continue
            if sim["verdict"] in ("DUPLICATE", "NEAR_DUPLICATE"):
                return {"ok": False, "reason": "duplicate", "of": e.get("id"),
                        "similarity": sim, "id": entry_id}
    rel = os.path.relpath(abs_file, os.path.dirname(os.path.abspath(library_path)))
    new = {
        "id": entry_id,
        "file": rel.replace("\\", "/"),
        "sceneTags": info["tags"],
        "keywords": info["keywords"],
        "prompt": info["prompt"],
        "license": license_name,
        "duration": round(info["features"]["duration_ms"] / 1000.0, 3),
        "priority": 1,
        "source": source or "auto_tag",
        "auto_tag_confidence": info["confidence"],
    }
    lib.setdefault("sounds", []).append(new)
    with open(library_path, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, indent=2)
    return {"ok": True, "id": entry_id, "entry": new}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", help="single audio file")
    ap.add_argument("--scan-dir", help="register every audio file in a folder")
    ap.add_argument("--id", help="library id for a single file")
    ap.add_argument("--library", default=R.DEFAULT_LIBRARY)
    ap.add_argument("--license", default="unknown",
                    help="license to record for new entries (default: unknown)")
    ap.add_argument("--source", default="auto_tag")
    ap.add_argument("--apply", action="store_true", help="write into index.json")
    ap.add_argument("--no-dedupe", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if not a.file and not a.scan_dir:
        ap.error("provide a file or --scan-dir")
    try:
        files = []
        if a.file:
            files.append(a.file)
        if a.scan_dir:
            for dp, _dn, fn in os.walk(a.scan_dir):
                for name in fn:
                    if name.lower().endswith((".wav", ".ogg", ".mp3", ".flac")):
                        files.append(os.path.join(dp, name))
        results = []
        for f in files:
            info = infer(f, a.ffmpeg)
            entry_id = a.id or R.slugify(os.path.splitext(os.path.basename(f))[0])
            item = {"id": entry_id, "tags": info["tags"],
                    "keywords": info["keywords"], "confidence": info["confidence"],
                    "prompt": info["prompt"], "warnings": info["warnings"]}
            if a.apply:
                if a.license == "unknown":
                    item["registration"] = {"ok": False, "reason": "license_unknown"}
                else:
                    item["registration"] = _register(
                        a.library, f, entry_id, info, a.license, a.source,
                        a.ffmpeg, not a.no_dedupe)
            results.append(item)
        out = {"count": len(results), "applied": bool(a.apply), "results": results}
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    out["ok"] = True
    print(json.dumps(out, ensure_ascii=False, indent=2 if a.json else None))
    return 0


if __name__ == "__main__":
    sys.exit(main())
