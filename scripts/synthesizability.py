#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Synthesizability grading for SEDS designs.

A design can be schema-valid yet impossible to render with the procedural
synths. This grades each entry as BLOCKED (cannot render), APPROXIMATION (will
render but materially differ from the request) or ACCEPTABLE, with the exact
field responsible. Runs alongside validate_seds, before spending render time.

  python scripts/synthesizability.py grade design.json --out grade.json
  python scripts/synthesizability.py grade design.json --strict

stdlib only.
"""

import argparse
import json
import re
import sys

KNOWN_KINDS = {"click", "tone", "noise", "impact", "sweep", "sine", "chirp",
               "step", "clicks", "beep", "blip", "alarm", "whoosh", "rise",
               "fall", "pulse", "bell", "ding", "tick", "tap", "thud", "pop",
               "hum", "buzz", "swell", "hit", "knock", "rustle"}
SYNTH_PARAM_KEYS = {"duration_ms", "pitch", "contour", "loudness_lufs",
                    "true_peak_db", "envelope", "timbre", "texture", "seed"}
MATERIAL_HINT = re.compile(r"concrete|brass|velvet|skin", re.I)


def grade_entry(entry, index=0):
    problems = []
    kind = str(entry.get("kind", "")).lower()
    if not kind:
        problems.append({"level": "BLOCKED", "field": "kind",
                         "why": "no synthesis recipe without a kind"})
    elif kind not in KNOWN_KINDS and not MATERIAL_HINT.search(kind):
        problems.append({"level": "BLOCKED", "field": "kind",
                         "why": "unknown kind %r — will fall back to generic tone" % kind})

    dur = entry.get("duration_ms")
    if isinstance(dur, (int, float)):
        if dur < 5:
            problems.append({"level": "BLOCKED", "field": "duration_ms",
                             "why": "shorter than 5 ms — envelope cannot be rendered"})
        elif dur > 60000:
            problems.append({"level": "APPROXIMATION", "field": "duration_ms",
                             "why": "very long cue — use ambience_long instead"})

    desc = " ".join(str(entry.get(k, "")) for k in ("description", "prompt", "intent"))
    if MATERIAL_HINT.search(desc) or MATERIAL_HINT.search(kind):
        problems.append({"level": "APPROXIMATION", "field": "timbre",
                         "why": "named physical material has no measured impulse model; "
                                "procedural timbre is an approximation"})

    envelope = entry.get("envelope") or {}
    if isinstance(envelope, dict):
        a = envelope.get("attack_ms", 0)
        d = envelope.get("decay_ms", 0)
        if isinstance(dur, (int, float)) and isinstance(a, (int, float)) and a > dur:
            problems.append({"level": "BLOCKED", "field": "envelope.attack_ms",
                             "why": "attack longer than the whole cue"})

    unknown = set(entry.keys()) - SYNTH_PARAM_KEYS - {
        "id", "kind", "duration_ms", "description", "prompt", "intent",
        "category", "tags", "license", "seed", "gain_db", "labels"}
    for key in sorted(unknown):
        problems.append({"level": "APPROXIMATION", "field": key,
                         "why": "parameter has no synth binding; ignored at render"})

    if any(p["level"] == "BLOCKED" for p in problems):
        grade = "BLOCKED"
    elif any(p["level"] == "APPROXIMATION" for p in problems):
        grade = "APPROXIMATION"
    else:
        grade = "ACCEPTABLE"
    return {"id": entry.get("id", "sfx_%d" % index), "grade": grade,
            "problems": problems}


def grade(doc, strict=False):
    sfx = doc.get("sfx") if isinstance(doc, dict) else doc
    if not isinstance(sfx, list):
        return {"ok": False, "error": "NO_SFX_LIST"}
    rows = [grade_entry(e, i) for i, e in enumerate(sfx) if isinstance(e, dict)]
    counts = {g: sum(1 for r in rows if r["grade"] == g)
              for g in ("BLOCKED", "APPROXIMATION", "ACCEPTABLE")}
    ready = counts["ACCEPTABLE"] + (0 if strict else counts["APPROXIMATION"])
    return {"ok": True, "entries": len(rows), "counts": counts,
            "ready_to_render": ready,
            "verdict": "READY" if counts["BLOCKED"] == 0 and
            (not strict or counts["APPROXIMATION"] == 0) else "NEEDS_WORK",
            "rows": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("design")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    with open(args.design, encoding="utf-8") as f:
        doc = json.load(f)
    rep = grade(doc, args.strict)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("verdict") == "READY" else 1


if __name__ == "__main__":
    sys.exit(main())
