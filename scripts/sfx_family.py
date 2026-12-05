#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Procedural SFX families: derive a whole family of sounds from one design.

`procedural_bank.py` is a curated catalog of individual sounds. A family is the
opposite: one design (a recipe + base params) plus one or more *parameter axes*
(a name, from, to, steps) — the tool expands every combination into distinct
entries, renders them, measures them, and returns a manifest. This is how game
audio stays consistent: 8 enemy hits that differ in pitch/noise, 5 door creaks,
a 3-step "grow more alarming" alert ladder.

    sfx_family.py --recipe impact --base '{"freq":180,"decay_ms":140}' \
        --axis pitch:0.8:1.6:3 --axis noise:0.1:0.5:2 --out family.json \
        --render --render-dir out/family

Every rendered member is deterministic (seeded from its id), measured, and
indexed in the manifest — the exact numbers an agent or a game designer needs
to pick "the 3rd pitch step" without guessing.

Design doc: a JSON file with {"base": {...}, "axes": [{"name","from","to","steps"}]}
is also accepted as positional input, so a design can be edited and re-run.
"""

import argparse
import hashlib
import itertools
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import procedural_bank as PB  # noqa: E402

# Recipes that take a "pitch"-like numeric param named differently.
# Extracted from procedural_bank.py recipe branches — verify with the source,
# never from memory. `impact` reads `body`, NOT `freq`; `droplet` reads
# `pitch` itself; chime/pluck/chip use note arrays (no single pitch param).
PITCH_KEYS = {
    "click": "freq", "alert": "f0", "sweep": "f0", "impact": "body",
    "call": "f0", "droplet": "pitch", "bubble": "f0", "motor": "f0",
    "gunshot": "body", "clash": "f0", "bed": "f0",
}

# What every recipe ACTUALLY reads (params found in its branch). Used to flag
# axes that would silently do nothing (e.g. `noise` on impact, which reads
# noise_decay_ms instead). Sourced from procedural_bank.py recipe branches.
RECIPE_PARAMS = {
    "click": ["freq", "tone", "decay_ms", "noise", "hits", "hit_gap_ms"],
    "chime": ["notes", "note_gap_ms", "decay_ms", "inharmonic"],
    "alert": ["f0", "f1", "pulses", "square", "decay_ms"],
    "sweep": ["f0", "f1", "curve", "noise"],
    "impact": ["body", "rumble", "crack_ms", "noise_decay_ms"],
    "bed": ["color", "lp", "swell_hz"],
    "step": ["thump", "brightness", "count", "noise_decay_ms"],
    "chip": ["notes", "note_ms", "wave"],
    "call": ["f0", "f1", "formant", "vibrato_hz"],
    "pluck": ["notes", "note_gap_ms", "decay_ms"],
    "droplet": ["pitch", "rate", "size"],
    "bubble": ["f0", "count", "rise"],
    "motor": ["f0", "grit", "harmonics", "wobble_hz"],
    "gunshot": ["body", "crack_freq", "crack_ms", "tail_ms"],
    "clash": ["f0", "ratios", "decay_ms"],
}


def resolve_pitch_key(recipe, params):
    """The primary pitch param for a recipe (the value the pitch axis touches)."""
    k = PITCH_KEYS.get(recipe)
    if k is not None:
        return k if k in params else None
    # guess: first numeric param that looks like a frequency
    for cand in ("freq", "f0", "note_base", "note"):
        if cand in params:
            return cand
    return None


def _axis_values(from_, to, steps):
    """Linearly spaced values, inclusive of both ends, steps >= 1."""
    steps = max(1, int(steps))
    if steps == 1:
        return [float(from_)]
    return [float(from_) + (float(to) - float(from_)) * i / (steps - 1.0)
            for i in range(steps)]


def expand(design, base_id="sfx", recipe=None):
    """Expand {base, axes[]} into a list of {id, params, axis_settings, axis_values}.

    A `pitch` axis maps to the recipe's real frequency parameter (impact->freq,
    sweep->f0, ...) so "pitch ladder" families actually change pitch; without
    this the axis would write a dead param the recipe never reads.
    """
    base = dict(design.get("base") or {})
    axes = design.get("axes") or []
    recipe = recipe or base.get("recipe") or design.get("recipe")
    pitch_key = None
    if recipe:
        pitch_key = resolve_pitch_key(recipe, base)
    if not axes:
        return [{"id": base_id, "params": base, "axis_settings": {},
                 "axis_values": {}}]

    combos = []
    for vals in itertools.product(*(_axis_values(a["from"], a["to"], a["steps"])
                                    for a in axes)):
        params = dict(base)
        settings = {}
        for a, v in zip(axes, vals):
            r = round(v, 4)
            # ONLY the axis literally named "pitch" maps to the recipe's real
            # frequency param; every other axis keeps its own name. (A bare
            # `pitch_key or name` here maps EVERY axis to pitch_key — rumble
            # would overwrite body and the family collapses to one sound.)
            if a["name"] == "pitch" and pitch_key:
                # pitch axis is a MULTIPLIER on the base frequency (0.8x..1.6x)
                # not an absolute Hz value; base fallback when unset.
                base_val = base.get(pitch_key, 100.0)
                params[pitch_key] = round(base_val * r, 4)
            else:
                params[a["name"]] = r
            settings[a["name"]] = r
        digest = hashlib.sha256(
            ("%s|%s" % (base_id, json.dumps(settings, sort_keys=True)))
            .encode("utf-8")).hexdigest()[:6]
        combo = {"id": "%s_%s" % (base_id, digest),
                 "params": params, "axis_settings": settings,
                 "axis_values": dict(settings)}
        combos.append(combo)
    return combos


def axis_effectiveness(design, recipe):
    """For each axis, does it change a param the recipe actually reads?

    Returns {axis_name: True/False}. A False means the axis writes a param the
    recipe branch ignores (e.g. `noise` on impact reads noise_decay_ms, so a
    plain `noise` axis would do nothing) — the caller should warn instead of
    silently generating a family where 6 members sound identical.
    """
    base = design.get("base") or {}
    pitch_key = resolve_pitch_key(recipe, base)
    out = {}
    for a in design.get("axes") or []:
        target = pitch_key if a["name"] == "pitch" else a["name"]
        reads = RECIPE_PARAMS.get(recipe, [])
        out[a["name"]] = target in reads
    return out


def to_bank_entries(design, family, base_id="sfx", prompt_template=None):
    """Build procedural_bank-style entries (recipes+params+scene tags) for the family."""
    recipe = (design.get("base") or {}).get("recipe") or design.get("recipe")
    if not recipe:
        raise ValueError("design needs base.recipe or a top-level recipe")
    base = {k: v for k, v in (design.get("base") or {}).items() if k != "recipe"}
    prompt_template = prompt_template or "%s %s" % (family, recipe)
    tags = (design.get("tags") or [family, recipe])[:6]
    entries = []
    for combo in expand(design, base_id, recipe=recipe):
        params = dict(base)
        params.update(combo["params"])
        entries.append({
            "id": combo["id"],
            "family": family,
            "recipe": recipe,
            "params": params,
            "axis_values": combo["axis_values"],
            "sceneTags": tags + [family],
            "keywords": tags + [recipe],
            "prompt": prompt_template % combo["axis_values"],
            "license": (design.get("license") or "commercial_safe"),
            "duration_ms": params.get("duration_ms", 400),
        })
    return entries


def render_family(entries, out_dir, ffmpeg="ffmpeg", sr=None):
    """Render every entry, measure it, return per-member metrics."""
    import inspect_audio as IA

    os.makedirs(out_dir, exist_ok=True)
    rows = []
    for e in entries:
        wav = os.path.join(out_dir, e["id"] + ".wav")
        if sr:
            PB.render_wav(e, wav, sr=sr)
        else:
            PB.render_wav(e, wav)
        feat = IA.analyze(wav, ffmpeg)
        rows.append({
            "id": e["id"], "file": wav, "recipe": e["recipe"],
            "params": e.get("params", {}),
            "duration_ms": feat["duration_ms"], "lufs": feat["lufs"],
            "true_peak_dbtp": feat["true_peak_dbtp"],
            "spectral_centroid_hz": feat["spectral_centroid_hz"],
            "flags": feat["flags"], "axis": e["axis_values"],
        })
    return rows


def manifest(design, rows, out_dir):
    m = {
        "family": design.get("family", "unnamed"),
        "recipe": design.get("base", {}).get("recipe"),
        "base": design.get("base", {}),
        "axes": design.get("axes", []),
        "members": len(rows),
        "out_dir": out_dir,
        "entries": rows,
    }
    path = os.path.join(out_dir, "family_manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=2)
    return path


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Expand a recipe + parameter axes into a rendered SFX family.")
    ap.add_argument("design", nargs="?", help="family design JSON (or use --recipe...)")
    ap.add_argument("--recipe", default=None)
    ap.add_argument("--base", default=None, help='JSON string, e.g. \'{"freq":180,"decay_ms":140}\'')
    ap.add_argument("--axis", action="append", default=[],
                    help="name:from:to:steps (repeatable)")
    ap.add_argument("--family", default="family")
    ap.add_argument("--base-id", default="sfx")
    ap.add_argument("--out", default=None, help="write design JSON here")
    ap.add_argument("--render", action="store_true")
    ap.add_argument("--render-dir", default=None)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)

    if args.design:
        with open(args.design, encoding="utf-8") as f:
            design = json.load(f)
    else:
        if not args.recipe:
            print(json.dumps({"error": "design file or --recipe required"}),
                  file=sys.stderr)
            return 2
        base = json.loads(args.base or "{}")
        base["recipe"] = args.recipe
        design = {"family": args.family, "base": base,
                  "axes": [dict(zip(("name", "from", "to", "steps"),
                                    a.split(":")))
                           for a in args.axis]}
    if not design.get("axes"):
        print(json.dumps({"error": "at least one axis required"}, ensure_ascii=False),
              file=sys.stderr)
        return 2

    entries = to_bank_entries(design, design.get("family", args.family),
                              args.base_id)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"family": design.get("family"), "base": design["base"],
                       "axes": design["axes"], "entries": entries},
                      f, ensure_ascii=False, indent=2)

    result = {"family": design.get("family", args.family),
              "recipe": design["base"].get("recipe"),
              "members": len(entries),
              "axis_effectiveness": {},
              "entries": [{"id": e["id"], "axis": e.get("axis_values", e.get("axis", {})),
                           "params": e["params"]} for e in entries]}
    if args.render:
        render_dir = args.render_dir or "family_out"
        rows = render_family(entries, render_dir, args.ffmpeg)
        mpath = manifest(design, rows, render_dir)
        result["rendered"] = len(rows)
        result["render_dir"] = os.path.abspath(render_dir)
        result["manifest"] = os.path.abspath(mpath)
        result["metrics"] = [{"id": r["id"], "lufs": r["lufs"],
                              "tp": r["true_peak_dbtp"],
                              "centroid": r["spectral_centroid_hz"],
                              "dur_ms": r["duration_ms"], "flags": r["flags"]}
                             for r in rows]
        fails = [r for r in rows if r["flags"]]
        if fails:
            result["flagged"] = [f["id"] for f in fails]
    # axes that would do nothing are surfaced loudly, not silently
    eff = axis_effectiveness(design, design["base"].get("recipe"))
    result["axis_effectiveness"] = {k: bool(v) for k, v in eff.items()}
    dead = [k for k, v in eff.items() if not v]
    if dead:
        result["warning"] = ("axes %s are not read by recipe %r (see "
                             "RECIPE_PARAMS); family members would sound "
                             "identical on those axes" %
                             (dead, design["base"].get("recipe")))
        print(json.dumps({"warning": result["warning"]}, ensure_ascii=False),
              file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())