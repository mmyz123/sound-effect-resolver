#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn sound-event cues into accessible caption timing (SRT/VTT/JSON).

Deaf and hard-of-hearing players need to know WHAT made a sound and WHERE it
came from, not just "[sound]". This reads the same cue sheet used for mixing
and emits timed captions with direction labels, preserving the mix timeline.

  python scripts/caption_timing.py cues.json --format srt --out cues.srt
  python scripts/caption_timing.py cues.json --format vtt --out cues.vtt
  python scripts/caption_timing.py cues.json --format json --out captions.json

Cue: {"id":"door","t_ms":1200,"duration_ms":400,"label":"door slams",
      "azimuth":-60,"importance":9}
"""

import argparse
import json
import os


def direction(az):
    if az is None:
        return ""
    a = float(az)
    if a < -45:
        return " (from the left)"
    if a > 45:
        return " (from the right)"
    if abs(a) <= 15:
        return " (in front)"
    return " (front-left)" if a < 0 else " (front-right)"


def _ts(ms, sep=","):
    ms = max(0, int(ms))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d%s%03d" % (h, m, s, sep, ms)


def build(cues, min_importance=0, min_duration_ms=80, style="bracket"):
    rows = []
    for c in cues:
        imp = float(c.get("importance", 5))
        dur = float(c.get("duration_ms", 200))
        if imp < min_importance or dur < min_duration_ms:
            continue
        text = c.get("label") or c.get("id") or "sound"
        text = text.strip()
        if style == "bracket":
            text = "[%s]" % text
        elif style == "caps":
            text = text.upper()
        text += direction(c.get("azimuth"))
        rows.append({"id": c.get("id", str(len(rows) + 1)),
                     "start_ms": float(c.get("t_ms", 0)),
                     "end_ms": float(c.get("t_ms", 0)) + dur,
                     "text": text, "importance": imp})
    rows.sort(key=lambda r: r["start_ms"])
    return {"ok": True, "cues": len(rows), "rows": rows,
            "note": "label + direction; importance filters low-priority background cues"}


def render(result, fmt="srt"):
    lines = []
    for i, r in enumerate(result["rows"], 1):
        if fmt == "srt":
            lines += [str(i),
                      "%s --> %s" % (_ts(r["start_ms"]), _ts(r["end_ms"])),
                      r["text"], ""]
        elif fmt == "vtt":
            lines += ["%s --> %s" % (_ts(r["start_ms"], "."),
                                     _ts(r["end_ms"], ".")),
                      r["text"], ""]
        elif fmt == "json":
            return json.dumps(result, ensure_ascii=False, indent=2)
        else:
            raise ValueError("unknown format: %s" % fmt)
    if fmt == "vtt":
        lines.insert(0, "WEBVTT\n")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cues")
    ap.add_argument("--format", choices=["srt", "vtt", "json"], default="srt")
    ap.add_argument("--min-importance", type=float, default=0)
    ap.add_argument("--min-duration-ms", type=float, default=80)
    ap.add_argument("--style", choices=["bracket", "plain", "caps"], default="bracket")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.cues, encoding="utf-8") as fh:
        data = json.load(fh)
    cues = data.get("cues", data) if isinstance(data, dict) else data
    res = build(cues, a.min_importance, a.min_duration_ms, a.style)
    text = render(res, a.format)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(text)
    res["file"] = os.path.abspath(a.out)
    res["format"] = a.format
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
