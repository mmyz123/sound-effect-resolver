#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Human-readable diff between two versions of a sound pack.

sha256 says "changed"; this says "got brighter / longer / louder / moved left".
Pairs clips by name, measures perceptual features on both sides, and emits a
change log with material thresholds so noise is suppressed. Useful when a
regenerated pack must be reviewed before release.

Commands:
  files  OLD.wav NEW.wav [--json OUT] [--threshold T]
  pack   OLD_DIR NEW_DIR [--json OUT] [--csv OUT] [--threshold T]
"""
import argparse
import csv
import json
import os
import sys


HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac")
# feature: (relative-change threshold, absolute-floor, unit, direction label)
RULES = {
    "duration_ms": (0.08, 5.0, "ms", ("shorter", "longer")),
    "spectral_centroid_hz": (0.12, 80.0, "Hz", ("darker", "brighter")),
    "spectral_flatness": (0.20, 0.03, "", ("more tonal", "noisier")),
    "lufs": (0.0, 1.0, "dB", ("quieter", "louder")),
    "true_peak_dbtp": (0.0, 0.8, "dB", ("lower peak", "higher peak")),
    "crest_factor_db": (0.0, 1.5, "dB", ("flatter", "more dynamic")),
    "attack_ms": (0.20, 3.0, "ms", ("faster attack", "slower attack")),
    "zcr": (0.15, 0.005, "", ("less noisy", "more noisy")),
}


def _features(path, ffmpeg):
    f = IA.analyze(path, ffmpeg)
    return {k: f.get(k) for k in RULES if isinstance(f.get(k), (int, float))}


def _human(key, old, new, rule):
    rel_t, abs_t, unit, labels = rule
    delta = new - old
    if abs(delta) < abs_t:
        return None
    if rel_t > 0 and abs(delta) < abs_t and abs(delta) / max(1e-9, abs(old)) < rel_t:
        return None
    if rel_t > 0 and abs(old) > 1e-9 and abs(delta) / abs(old) < rel_t and abs(delta) < abs_t * 3:
        return None
    direction = labels[1] if delta > 0 else labels[0]
    if unit == "dB":
        return "%s %.1f dB" % (direction, abs(delta))
    if unit == "Hz":
        return "%s %.0f Hz" % (direction, abs(delta))
    if unit == "ms":
        return "%s %.1f ms" % (direction, abs(delta))
    return "%s %.3f" % (direction, abs(delta))


def _diff_one(old, new, ffmpeg):
    a, b = _features(old, ffmpeg), _features(new, ffmpeg)
    changes = []
    for key, rule in RULES.items():
        if key not in a or key not in b:
            continue
        text = _human(key, a[key], b[key], rule)
        if text:
            changes.append({"feature": key, "old": round(a[key], 3),
                            "new": round(b[key], 3),
                            "delta": round(b[key] - a[key], 3),
                            "description": text})
    return {"file": os.path.basename(new), "old": os.path.abspath(old),
            "new": os.path.abspath(new), "changed": bool(changes),
            "changes": changes,
            "summary": "; ".join(c["description"] for c in changes) or "no material change"}


def _index(directory):
    out = {}
    for base, dirs, names in os.walk(directory):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in names:
            if fn.lower().endswith(AUDIO_EXT):
                full = os.path.join(base, fn)
                out[os.path.relpath(full, directory).replace("\\", "/")] = full
    return out


def files_diff(old, new, ffmpeg="ffmpeg"):
    return {"ok": True, "mode": "files", "diff": _diff_one(old, new, ffmpeg)}


def pack_diff(old_dir, new_dir, ffmpeg="ffmpeg"):
    a, b = _index(old_dir), _index(new_dir)
    added, removed = sorted(set(b) - set(a)), sorted(set(a) - set(b))
    common = sorted(set(a) & set(b))
    diffs = []
    for rel in common:
        d = _diff_one(a[rel], b[rel], ffmpeg)
        d["file"] = rel
        diffs.append(d)
    changed = [d for d in diffs if d["changed"]]
    return {"ok": True, "mode": "pack",
            "added": added, "removed": removed,
            "unchanged_count": len(common) - len(changed),
            "changed_count": len(changed),
            "diffs": changed,
            "summary": _summarise(added, removed, changed)}


def _summarise(added, removed, changed):
    parts = []
    if added:
        parts.append("%d added" % len(added))
    if removed:
        parts.append("%d removed" % len(removed))
    if changed:
        parts.append("%d materially changed" % len(changed))
    if not parts:
        parts.append("no material change")
    return "; ".join(parts)


def _write_csv(diffs, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["file", "feature", "old", "new", "delta", "description"])
        for d in diffs:
            for c in d["changes"]:
                w.writerow([d["file"], c["feature"], c["old"], c["new"],
                            c["delta"], c["description"]])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("files")
    p.add_argument("old"); p.add_argument("new")
    p.add_argument("--ffmpeg", default="ffmpeg"); p.add_argument("--json", dest="json_out")
    p = sub.add_parser("pack")
    p.add_argument("old_dir"); p.add_argument("new_dir")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--json", dest="json_out"); p.add_argument("--csv", dest="csv_out")
    a = ap.parse_args(argv)
    out = (files_diff(a.old, a.new, a.ffmpeg) if a.cmd == "files"
           else pack_diff(a.old_dir, a.new_dir, a.ffmpeg))
    if getattr(a, "csv_out", None) and a.cmd == "pack":
        _write_csv(out["diffs"], a.csv_out)
        out["csv"] = os.path.abspath(a.csv_out)
        out.pop("diffs", None)
    if getattr(a, "json_out", None):
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
