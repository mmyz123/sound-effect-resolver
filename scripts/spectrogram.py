#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Spectrogram / waveform PNG export for reports, docs and posters.

`inspect_audio.py` gives numbers; sometimes you need the *picture* — a
spectrogram or a waveform PNG to drop into a design doc, a QA report, or a
compare panel. This is a thin, deterministic wrapper over ffmpeg's
showspectrumpic / showwavespic with sane defaults and a summary JSON:

    spectrogram.py in.wav --out spec.png
    spectrogram.py in.wav --out spec.png --type waveform --height 240
    spectrogram.py a.wav b.wav --out-dir shots/          # one PNG per input
    spectrogram.py in.wav --out spec.png --palette viridis --json

Options:
  --type spectrogram|waveform     default spectrogram
  --width/--height                output size (default 1200x300 spectrogram,
                                  1200x180 waveform)
  --palette    magma|viridis|inferno|cool|rainbow|yellow|green|red|gray
  --legend     draw the frequency axis legend (default on for spectrogram)
  --title      draw a one-line title back into the image (optional)

Every call returns a JSON line: {out, size, source, duration_ms, type,
command} so an agent can verify the export really happened.
"""

import argparse
import json
import os
import subprocess
import sys

PALETTES = ("magma", "viridis", "inferno", "cool", "rainbow", "yellow",
            "green", "red", "gray", "jet")
VALID_TYPES = ("spectrogram", "waveform")


def export(src, out, kind="spectrogram", width=1200, height=300,
           palette="magma", legend=True, title=None,
           ffmpeg="ffmpeg"):
    if kind not in VALID_TYPES:
        raise ValueError("unknown type %r (choose %s)" %
                         (kind, ", ".join(VALID_TYPES)))
    if palette not in PALETTES:
        raise ValueError("unknown palette %r" % palette)
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)

    if kind == "spectrogram":
        filt = ("showspectrumpic=s=%dx%d:legend=%d:scale=log:color=%s"
                % (width, height, 1 if legend else 0, palette))
    else:
        filt = ("showwavespic=s=%dx%d:colors=%s" % (width, height, palette))
    if title:
        # drawtext must live INSIDE the same -lavfi graph (simple -vf cannot
        # be combined with a complex filtergraph)
        filt += (",drawtext=text='%s':x=(w-text_w)/2:y=8:"
                 "box=1:boxcolor=black@0.5:boxborderw=8:fontcolor=white:"
                 "fontsize=20" % _escape_drawtext(title))

    cmd = [ffmpeg, "-y", "-v", "error", "-i", src, "-lavfi", filt, out]
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s\n%s" %
                           (" ".join(cmd), p.stderr.decode("utf-8", "replace")[-600:]))

    import inspect_audio as IA
    feat = IA.analyze(src, ffmpeg)
    return {
        "out": os.path.abspath(out),
        "source": os.path.abspath(src),
        "type": kind,
        "size": "%dx%d" % (width, height),
        "palette": palette if kind == "spectrogram" else None,
        "duration_ms": feat.get("duration_ms"),
        "lufs": feat.get("lufs"),
        "bytes": os.path.getsize(out),
    }


def _escape_drawtext(title):
    # escape user text for ffmpeg drawtext inside a filtergraph string
    return (str(title).replace("\\", "\\\\")
            .replace(":", "\\:")
            .replace("'", "\\'")
            .replace(",", "\\,")
            .replace(";", "\\;"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="audio files")
    ap.add_argument("--out", default=None, help="PNG path (single input)")
    ap.add_argument("--out-dir", default=None, help="dir for per-input PNGs")
    ap.add_argument("--type", default="spectrogram", choices=VALID_TYPES)
    ap.add_argument("--width", type=int, default=1200)
    ap.add_argument("--height", type=int, default=None)
    ap.add_argument("--palette", default="magma", choices=PALETTES)
    ap.add_argument("--no-legend", action="store_true")
    ap.add_argument("--title", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)

    if args.height is None:
        default_h = 300 if args.type == "spectrogram" else 180
        args.height = default_h
    results = []
    for i, src in enumerate(args.inputs):
        if not os.path.exists(src):
            print(json.dumps({"error": "missing input %s" % src},
                             ensure_ascii=False), file=sys.stderr)
            results.append({"source": src, "error": "missing"})
            continue
        if len(args.inputs) == 1 and args.out:
            out = args.out
        else:
            base = os.path.splitext(os.path.basename(src))[0]
            d = args.out_dir or os.path.dirname(os.path.abspath(src))
            out = os.path.join(d, "%s_%s.png" % (base, args.type))
        try:
            r = export(src, out, args.type, args.width, args.height,
                       args.palette, not args.no_legend,
                       args.title, args.ffmpeg)
            results.append(r)
        except Exception as e:
            print(json.dumps({"error": str(e), "source": src},
                             ensure_ascii=False), file=sys.stderr)
            results.append({"source": src, "error": str(e)})

    if not args.json and args.out:
        r = results[0]
        if "out" in r:
            print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0 if "out" in r else 1
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all("out" in r for r in results if "error" not in r) else 1


if __name__ == "__main__":
    sys.exit(main())