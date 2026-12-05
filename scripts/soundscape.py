#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn a scene description into a layered soundscape and a mixed WAV.

Bridges the gap between "give me rain" and the existing layer_stack renderer:
it decides *which* layers a scene needs, at what level/pan/time, then renders
both the individual stems and the final bus. All sources come from the
deterministic procedural bank or the resolver's library-first path.

  python scripts/soundscape.py "雨夜 小巷 脚步" --out ./alley --duration 8
  python scripts/soundscape.py "forest birds wind" --dry-run
"""

import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import layer_stack as LS  # noqa: E402

# element: (match words, source, gain_db, pan, lowpass_hz, rhythm_ms)
ELEMENTS = {
    "rain":      (["rain", "rainy", "雨"], "bank:ambient_rain", -7, 0.0, 9000, 0),
    "wind":      (["wind", "gust", "风"], "bank:ambient_wind", -10, 0.2, 3000, 0),
    "night":     (["night", "夜晚", "夜里"], "bank:ambient_night", -14, -0.2, 6000, 0),
    "traffic":   (["traffic", "road", "车流", "街道"], "bank:ambient_traffic", -12, 0.4, 4000, 0),
    "city":      (["city", "城市"], "bank:ambient_city_hum", -14, 0.0, 3500, 0),
    "fire":      (["fire", "crackle", "壁炉", "火"], "bank:ambient_fire", -9, -0.3, 7000, 0),
    "ocean":     (["ocean", "waves", "sea", "海"], "bank:ambient_ocean", -8, 0.0, 5000, 0),
    "stream":    (["stream", "brook", "溪流"], "bank:ambient_stream", -10, -0.2, 8000, 0),
    "birds":     (["bird", "birds", "鸟"], "bank:call_bird", -14, 0.5, 9000, 2100),
    "footsteps": (["footstep", "footsteps", "walk", "脚步", "走路"],
                  "bank:step_gravel", -4, 0.0, 6000, 520),
    "drips":     (["drip", "dripping", "水滴"], "bank:water_drip_metal_small",
                  -10, -0.35, 9000, 950),
    "clock":     (["clock", "tick", "时钟"], "bank:mech_clock", -14, 0.35, 6000, 1000),
    "door":      (["door", "门"], "bank:mech_door_open", -6, 0.0, 6000, 0),
    "metal":     (["metal", "金属"], "bank:impact_metal_hit", -8, 0.2, 9000, 0),
    "thunder":   (["thunder", "雷"], "query:thunder distant rumble", -6, -0.4, 1200, 0),
    "typing":    (["typing", "keyboard", "键盘"], "query:keyboard typing clicks",
                  -12, 0.3, 7000, 320),
    "crowd":     (["crowd", "people", "人群"], "query:crowd murmur ambience",
                  -12, 0.0, 2500, 0),
}


def parse_scene(text):
    lower = text.lower()
    found = []
    for name, (words, *_rest) in ELEMENTS.items():
        if any(w in lower for w in words):
            found.append(name)
    return found


def build_design(text, duration_s=8.0, lufs=-18.0, tp=-1.5):
    names = parse_scene(text)
    if not names:
        raise ValueError("no known scene elements in %r; known: %s" %
                         (text, ", ".join(sorted(ELEMENTS))))
    layers = []
    plan = []
    for name in names:
        words, source, gain, pan, lp, rhythm = ELEMENTS[name]
        if rhythm <= 0:
            layers.append({"source": source, "gain_db": gain, "pan": pan,
                           "lowpass_hz": lp})
            plan.append({"element": name, "source": source, "at_ms": 0,
                         "gain_db": gain})
        else:
            count = max(1, min(14, int(duration_s * 1000 / rhythm)))
            for i in range(count):
                jitter = ((i * 37) % 11 - 5) * 8  # deterministic, small
                at = int(i * rhythm + jitter)
                if at >= duration_s * 1000:
                    break
                layers.append({"source": source, "gain_db": gain,
                               "pan": max(-0.9, min(0.9, pan + ((i % 5) - 2) * 0.08)),
                               "lowpass_hz": lp, "at_ms": at})
                plan.append({"element": name, "source": source, "at_ms": at,
                             "gain_db": gain})
    return {"name": "soundscape:" + text, "scene": text,
            "elements": names,
            "bus": {"lufs": lufs, "tp": tp, "sr": 48000},
            "layers": layers, "plan": plan}


def render(design, out_dir, ffmpeg="ffmpeg", library=None, keep_stems=True):
    os.makedirs(out_dir, exist_ok=True)
    design_path = os.path.join(out_dir, "design.json")
    with open(design_path, "w", encoding="utf-8") as f:
        json.dump(design, f, ensure_ascii=False, indent=2)

    work = os.path.join(out_dir, "_work")
    mix = os.path.join(out_dir, "mix.wav")
    report = LS.render_stack(design, mix, library=library, ffmpeg=ffmpeg,
                             workdir=work)
    if keep_stems:
        stem_dir = os.path.join(out_dir, "stems")
        os.makedirs(stem_dir, exist_ok=True)
        copied = []
        for i in range(len(design["layers"])):
            src = os.path.join(work, "layer_%02d.wav" % i)
            if os.path.exists(src):
                dst = os.path.join(stem_dir, "layer_%02d.wav" % i)
                shutil.copyfile(src, dst)
                copied.append(dst)
        report["stems"] = copied
    else:
        shutil.rmtree(work, ignore_errors=True)
    report["design"] = design_path
    report["elements"] = design["elements"]
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scene")
    ap.add_argument("--out")
    ap.add_argument("--duration", type=float, default=8.0)
    ap.add_argument("--lufs", type=float, default=-18.0)
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--library")
    ap.add_argument("--no-stems", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    design = build_design(a.scene, a.duration, a.lufs, a.tp)
    if not a.dry_run and not a.out:
        ap.error("--out is required unless --dry-run")
    if a.dry_run:
        print(json.dumps(design, ensure_ascii=False, indent=2))
        return 0
    report = render(design, a.out, a.ffmpeg, a.library, not a.no_stems)
    print(json.dumps({k: report[k] for k in
                      ("elements", "output", "duration_ms", "lufs",
                       "true_peak_dbtp", "stems", "design")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
