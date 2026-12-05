#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic game-audio variations from one source clip.

Game audio routinely needs N slightly different takes of the same sound so
repeated triggers do not sound like a loop. This tool derives them from a
single source with a fixed seed: pitch (duration-preserving), tempo, gain and
spectral tilt. Every take is optionally EBU R128 normalized and then measured,
so the pack ships with an auditable manifest rather than guesses.

  python scripts/variation.py click.wav --out ./click_vars --count 8 --seed 7
  python scripts/variation.py hit.wav --preset wide --lufs -18 --json

No third-party Python packages; ffmpeg + stdlib only.
"""

import argparse
import csv
import json
import os
import random
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import audio_post as AP  # noqa: E402
import inspect_audio as IA  # noqa: E402

SR = 48000

PRESETS = {
    # semitone candidates, tempo spread, gain spread (dB), tilt spread (dB)
    "subtle": ((-1, 0, 1), 0.03, 0.8, 1.0),
    "game": ((-2, -1, 0, 1, 2), 0.06, 1.5, 2.0),
    "wide": ((-4, -3, -2, -1, 0, 1, 2, 3, 4), 0.10, 2.5, 3.5),
}


def _run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s" % p.stderr.strip()[-500:])
    return p.stderr


def _filter_chain(ratio, tempo, gain_db, tilt_db):
    """ffmpeg filter graph: resample, pitch-shift (duration kept), stretch, EQ."""
    parts = ["aresample=%d" % SR]
    if abs(ratio - 1.0) > 1e-6:
        # asetrate changes pitch AND duration; atempo restores the duration.
        parts += ["asetrate=%d*%.6f" % (SR, ratio),
                  "aresample=%d" % SR,
                  "atempo=%.6f" % (1.0 / ratio)]
    if abs(tempo - 1.0) > 1e-6:
        parts.append("atempo=%.6f" % tempo)
    if abs(gain_db) > 1e-6:
        parts.append("volume=%.6f" % (10 ** (gain_db / 20.0)))
    if abs(tilt_db) > 1e-6:
        parts.append("treble=g=%.2f:f=3000" % tilt_db)
    return ",".join(parts)


def make_variations(src, out_dir, count=6, seed=42, lufs=-18.0, tp=-1.5,
                    preset="game", ffmpeg="ffmpeg", normalize=True,
                    include_original=False):
    """Render `count` deterministic variations; return a report dict.

    With seed S and identical parameters the output WAVs are byte-identical.
    `include_original` adds the untouched source (normalized if requested) as
    the first entry, which is handy for A/B listening against the original.
    """
    if not os.path.isfile(src):
        raise FileNotFoundError(src)
    if preset not in PRESETS:
        raise ValueError("unknown preset: %s" % preset)
    semitones, tempo_spread, gain_spread, tilt_spread = PRESETS[preset]
    rng = random.Random(int(seed))
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(src))[0]

    rows = []
    order = []
    if include_original:
        order.append(("orig", 0, 1.0, 0.0, 0.0))
    for i in range(1, count + 1):
        # Cycle through semitone candidates first so a small N still spans the
        # useful range, then shuffle with the seed for reproducible ordering.
        semis = semitones[(i - 1) % len(semitones)]
        if len(semitones) > 1:
            semis += rng.choice([0, 0, 0, -1, 1]) if preset == "wide" else 0
        order.append((semis,
                      rng.uniform(1.0 - tempo_spread, 1.0 + tempo_spread),
                      rng.uniform(-gain_spread, gain_spread),
                      rng.uniform(-tilt_spread, tilt_spread)))

    for idx, (semis, tempo, gain_db, tilt_db) in enumerate(order, 1):
        ratio = 2 ** (float(semis) / 12.0)
        name = "%s_var%02d%s.wav" % (stem, idx, "_orig" if semis == "orig" else "")
        dst = os.path.join(out_dir, name)
        tmp = os.path.join(out_dir, ".tmp_%02d.wav" % idx)
        chain = _filter_chain(ratio, tempo, gain_db, tilt_db)
        _run([ffmpeg, "-y", "-v", "error", "-i", src, "-af", chain,
              "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s24le", tmp])
        if normalize and lufs is not None:
            AP.normalize(ffmpeg, tmp, dst, lufs=lufs, tp=tp)
            os.remove(tmp)
        else:
            shutil.move(tmp, dst)

        feat = IA.analyze(dst, ffmpeg)
        quality = IA.quality_score(feat)
        rows.append({
            "index": idx,
            "file": name,
            "semitones": semis,
            "ratio": round(ratio, 6),
            "tempo": round(tempo, 4),
            "gain_db": round(gain_db, 2),
            "tilt_db": round(tilt_db, 2),
            "duration_ms": feat["duration_ms"],
            "lufs": feat["lufs"],
            "peak_dbfs": feat["peak_dbfs"],
            "quality_score": quality["score"],
            "quality_grade": quality["grade"],
            "filter": chain,
        })

    manifest = os.path.join(out_dir, "variations.csv")
    with open(manifest, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    report = {
        "source": os.path.abspath(src),
        "out_dir": os.path.abspath(out_dir),
        "count": len(rows),
        "seed": int(seed),
        "preset": preset,
        "lufs_target": lufs if normalize else None,
        "manifest": manifest,
        "variations": rows,
    }
    with open(os.path.join(out_dir, "variations.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", help="source audio file")
    ap.add_argument("--out", default="./variations", help="output directory")
    ap.add_argument("--count", type=int, default=6)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--preset", choices=sorted(PRESETS), default="game")
    ap.add_argument("--lufs", type=float, default=-18.0)
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--no-normalize", action="store_true")
    ap.add_argument("--include-original", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--json", action="store_true", help="print full report JSON")
    a = ap.parse_args(argv)
    try:
        r = make_variations(a.src, a.out, a.count, a.seed, a.lufs, a.tp,
                            a.preset, a.ffmpeg, not a.no_normalize,
                            a.include_original)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    print(json.dumps(r if a.json else {
        "ok": True, "count": r["count"], "manifest": r["manifest"],
        "files": [v["file"] for v in r["variations"]],
        "quality": [v["quality_score"] for v in r["variations"]],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
