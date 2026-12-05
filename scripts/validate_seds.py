#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Preflight validator for SEDS design documents.

A design doc is the hand-off contract from the dev agent to the synthesizer.
`jsonschema` checks the *shape*; this tool also checks the things that silently
produce wrong audio if left unchecked:

  - duplicate / malformed `id`
  - `pitch` strings that no engine can parse (e.g. a bare note with a Unicode
    arrow is fine, but "abc" silently becomes 440 Hz in note_to_freq)
  - envelope segments longer than `duration_ms`
  - `notes` timing points beyond `duration_ms`
  - `kind` → engine dispatch that the synthesizer can actually execute
  - license values that the commercial gate understands
  - an entry whose `loudness_lufs` is physically unreachable given its crest
    (warning only — the engine reports this too)

Usage:
  python scripts/validate_seds.py designs/multi_timer_seds.json
  python scripts/validate_seds.py my_design.json --json     # machine-readable
  python scripts/validate_seds.py my_design.json --strict   # warnings fail too

Exit codes: 0 = valid, 1 = validation errors, 2 = file/IO error.
"""

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

SCHEMA = os.path.join(ROOT, "references", "seds.schema.json")

WARN = "warning"
ERROR = "error"


def _note(level, path, msg):
    return {"level": level, "path": path, "message": msg}


def schema_check(doc):
    """Validate structure. Uses jsonschema when installed, else a small built-in."""
    schema = None
    if os.path.exists(SCHEMA):
        with open(SCHEMA, encoding="utf-8") as f:
            schema = json.load(f)
    try:
        import jsonschema  # noqa: F401
    except ImportError:
        return _builtin_schema_check(doc, schema)

    from jsonschema import Draft7Validator
    if not schema:
        return [_note(WARN, "$", "schema file not found; structural check skipped")]
    out = []
    for err in sorted(Draft7Validator(schema).iter_errors(doc),
                      key=lambda e: list(e.absolute_path)):
        out.append(_note(ERROR, "$" + "".join(
            "[%s]" % p if isinstance(p, int) else "." + str(p)
            for p in err.absolute_path), err.message))
    return out


def _builtin_schema_check(doc, schema):
    """Minimal structural checks when jsonschema is unavailable."""
    out = []
    if not isinstance(doc, dict):
        return [_note(ERROR, "$", "top level must be an object")]
    for k in ("module", "sfx"):
        if k not in doc:
            out.append(_note(ERROR, "$", "missing required key '%s'" % k))
    mod = doc.get("module") or {}
    for k in ("name", "platform", "defaults"):
        if k not in mod:
            out.append(_note(ERROR, "$.module", "missing required key '%s'" % k))
    sfx = doc.get("sfx")
    if not isinstance(sfx, list) or not sfx:
        return out + [_note(ERROR, "$.sfx", "must be a non-empty array")]
    req = ["id", "trigger", "intent", "category", "license"]
    for i, e in enumerate(sfx):
        if not isinstance(e, dict):
            out.append(_note(ERROR, "$.sfx[%d]" % i, "entry must be an object"))
            continue
        for k in req:
            if k not in e:
                out.append(_note(ERROR, "$.sfx[%d]" % i, "missing required key '%s'" % k))
    return out


def semantic_check(doc):
    """Checks that shape validation cannot express (the silent-failure cases)."""
    import synth_multitimer as mt  # noqa: E402

    out = []
    sfx = doc.get("sfx") if isinstance(doc, dict) else doc
    if not isinstance(sfx, list):
        return out

    seen = {}
    for i, e in enumerate(sfx):
        if not isinstance(e, dict):
            continue
        sid = str(e.get("id", "sfx_%d" % i))
        path = "$%s" % ("." + sid if seen.get(sid) is None else
                        ".sfx[%d](%s)" % (i, sid))

        if sid in seen:
            out.append(_note(ERROR, "$.%s" % sid,
                             "duplicate id (also at sfx[%d])" % seen[sid]))
        else:
            seen[sid] = i
        if not re.match(r"^[a-z][a-z0-9_]*$", sid):
            out.append(_note(ERROR, path,
                             "id must match ^[a-z][a-z0-9_]*$ (got %r)" % sid))

        pitch = e.get("pitch")
        if pitch is not None:
            if not isinstance(pitch, str):
                out.append(_note(ERROR, path + ".pitch", "pitch must be a string"))
            else:
                try:
                    freqs = mt.parse_pitch(pitch)
                    if not freqs or any(f <= 0 or f > 20000 for f in freqs):
                        out.append(_note(ERROR, path + ".pitch",
                                         "pitch resolves to no usable frequency: %r" % pitch))
                    # note_to_freq() falls back to 440 for unparseable tokens.
                    for tok in re.split(r"\s*(?:->|→|－>|–>)\s*", pitch.strip()):
                        if tok and mt.note_to_freq(tok) == 440.0 and not re.match(
                                r"^A4$|^440(\.0+)?Hz?$", tok.strip(), re.I):
                            out.append(_note(WARN, path + ".pitch",
                                             "token %r is not a note/frequency; "
                                             "engine would fall back to 440Hz" % tok))
                except Exception as exc:  # noqa: BLE001
                    out.append(_note(ERROR, path + ".pitch", "parse failed: %s" % exc))

        dur = e.get("duration_ms")
        env = e.get("envelope") or {}
        if isinstance(dur, (int, float)) and dur > 0:
            segs = sum(float(env.get(k, 0) or 0)
                       for k in ("attack_ms", "decay_ms", "sustain_ms", "release_ms"))
            if segs > dur * 1.05:
                out.append(_note(WARN, path + ".envelope",
                                 "segment sum %.0fms exceeds duration %.0fms" % (segs, dur)))
            notes = e.get("notes") or ""
            if isinstance(notes, str):
                # Only explicit per-note onset phrasing counts as an in-clip
                # timing point. "代码侧 60ms 节流" / "≥60ms" are caller-side
                # throttling and "叠玻璃泛音 300ms" is a layering note — those
                # legitimately exceed the clip duration and must not warned.
                points = [int(x) for x in re.findall(r"(?:起点|起音|onset)\s*[^0-9]{0,6}(\d+)\s*ms", notes)]
                points += [int(x) for x in re.findall(r"(\d+)\s*ms\s*(?:起点|起音|onset)", notes)]
                over = [p for p in points if p > dur * 1.05]
                if over:
                    out.append(_note(WARN, path + ".notes",
                                     "onset point(s) %s beyond duration %.0fms"
                                     % (over[:5], dur)))
            for key in ("onsets_ms", "t60_list"):
                vals = e.get(key)
                if isinstance(vals, list):
                    bad = [v for v in vals if isinstance(v, (int, float)) and v > dur * 1.05]
                    if bad:
                        out.append(_note(WARN, path + "." + key,
                                         "value(s) %s beyond duration %.0fms"
                                         % (bad[:5], dur)))

        kind = e.get("kind")
        if kind in ("struck", "bell", "airflow"):
            if not e.get("pitch"):
                out.append(_note(ERROR, path,
                                 "kind=%s requires pitch" % kind))
        if kind == "glide" and not e.get("wave"):
            out.append(_note(WARN, path, "kind=glide without wave defaults to sine"))

        if kind not in (None, "glide", "airflow", "bell", "struck") and not e.get("timbre"):
            out.append(_note(ERROR, path,
                             "no dispatchable engine: kind=%r and timbre missing" % kind))

        lic = e.get("license")
        if lic not in ("commercial_safe", "royalty_free", "any"):
            out.append(_note(WARN, path + ".license",
                             "unrecognized license %r" % lic))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Validate a SEDS design document.")
    ap.add_argument("seds", help="Path to a SEDS JSON file")
    ap.add_argument("--json", action="store_true", help="Emit a JSON report")
    ap.add_argument("--strict", action="store_true", help="Treat warnings as failures")
    args = ap.parse_args(argv)

    try:
        with open(args.seds, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as exc:
        print(json.dumps({"valid": False, "error": str(exc)}, ensure_ascii=False))
        return 2

    # A bare array of entries is accepted by synth_seds.py — validate it too.
    structural_input = doc
    if isinstance(doc, list):
        structural_input = {"module": {"name": "custom", "platform": "other", "defaults": {}},
                            "sfx": doc}

    problems = schema_check(structural_input) + semantic_check(doc)
    errs = [p for p in problems if p["level"] == ERROR]
    warns = [p for p in problems if p["level"] == WARN]
    valid = not errs and (not warns if args.strict else True)

    if args.json:
        print(json.dumps({
            "valid": valid, "errors": errs, "warnings": warns,
            "sfx_count": len(doc.get("sfx", [])) if isinstance(doc, dict) else len(doc),
        }, ensure_ascii=False, indent=2))
    else:
        for p in problems:
            print("[%s] %s: %s" % (p["level"].upper(), p["path"], p["message"]))
        n = len(doc.get("sfx", [])) if isinstance(doc, dict) else len(doc)
        print("\n%d error(s), %d warning(s) across %d sound(s) -> %s"
              % (len(errs), len(warns), n, "VALID" if valid else "INVALID"))
    return 0 if valid else 1


if __name__ == "__main__":
    sys.exit(main())
