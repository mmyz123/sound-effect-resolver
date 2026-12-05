"""Natural-language sound offsets — deterministic DSP, no generative model.

Apply perceptual offsets ("brighter", "darker", "longer", "softer", "更亮",
"更长", "更柔和"...) to an existing sound. Each offset maps to explicit ffmpeg
filters or sample-domain operations with fixed parameters, so results are
reproducible and measurable. After rendering, inspect_audio measures the before
/after features so you can verify the change actually happened.

This is the deterministic counterpart to diffusion-style "make it brighter"
prompts: it cannot invent new recordings, but for UI/game/foley tweaks it is
instant, offline, free and auditable.

Usage:
  python scripts/alter_audio.py in.wav --brighter --out out.wav
  python scripts/alter_audio.py in.wav "更亮 更长 更柔和" --out out.wav
  python scripts/alter_audio.py in.wav --darker --longer 1.5 --soften --out out.wav
  python scripts/alter_audio.py in.wav --reverb --lufs -18 --out out.wav
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# Chinese / English cues -> canonical offset names. A phrase can carry several.
CUE_MAP = {
    "brighter": "brighter", "bright": "brighter", "crisper": "brighter",
    "更亮": "brighter", "亮": "brighter", "清脆": "brighter", "尖锐": "brighter",
    "darker": "darker", "dark": "darker", "muffled": "darker", "warmer": "darker",
    "更暗": "darker", "暗": "darker", "低沉": "darker", "沉闷": "darker", "柔和": "darker",
    "longer": "longer", "长": "longer", "延长": "longer", "持续": "longer",
    "shorter": "shorter", "短": "shorter", "缩短": "shorter",
    "softer": "softer", "soft": "softer", "gentler": "softer", "quieter": "softer",
    "更柔": "softer", "轻柔": "softer", "轻": "softer", "小声": "softer",
    "louder": "louder", "loud": "louder", "更强": "louder", "响亮": "louder",
    "reverb": "reverb", "echo": "reverb", "混响": "reverb", "回声": "reverb",
    "punchier": "punchy", "punch": "punchy", "有力": "punchy", "冲击": "punchy",
}


def parse_offsets(phrases):
    """Map free-text phrases to an ordered list of canonical offset names."""
    found = []
    for phrase in phrases:
        low = phrase.lower()
        for cue, name in CUE_MAP.items():
            if cue in low and name not in found:
                found.append(name)
    return found


def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s" % r.stderr.strip()[-400:])
    return r


def build_filter(offsets, amount, ffmpeg):
    """Return (filter_chain, needs_two_stage_stretch).

    Two stages are used when tempo change is requested: filters first, then a
    dedicated atempo pass (keeps pitch). Everything else is one ffmpeg call.
    """
    parts = []
    stretch = None
    for off in offsets:
        if off == "brighter":
            parts.append("highshelf=f=2500:g=%d" % round(4 * amount))
            parts.append("treble=g=%d" % round(2 * amount))
        elif off == "darker":
            parts.append("lowshelf=f=400:g=%d" % round(4 * amount))
            parts.append("treble=g=%d" % round(-4 * amount))
        elif off == "softer":
            parts.append("lowpass=f=%d" % max(1200, round(7000 / amount)))
            parts.append("volume=%0.2f" % (1.0 / (1.0 + 0.5 * amount)))
        elif off == "louder":
            parts.append("volume=%0.2f" % (1.0 + 0.7 * amount))
        elif off == "longer":
            stretch = 1.0 / max(0.25, amount)
        elif off == "shorter":
            stretch = min(4.0, amount)
        elif off == "reverb":
            parts.append("aecho=0.8:0.88:40:0.3")
        elif off == "punchy":
            parts.append("highshelf=f=3000:g=%d" % round(3 * amount))
            parts.append("acompressor=threshold=-18dB:ratio=3:attack=5:release=60")
    return (",".join(parts) if parts else "anull"), stretch


def alter(src, dst, offsets, amount=1.0, ffmpeg="ffmpeg", lufs=None, tp=-1.5):
    """Render an altered copy. Returns an audit dict with before/after features."""
    import inspect_audio as IA
    import audio_post as AP

    if not os.path.exists(src):
        raise FileNotFoundError(src)
    before = IA.analyze(src, ffmpeg)
    chain, stretch = build_filter(offsets, amount, ffmpeg)

    tmpdir = tempfile.mkdtemp(prefix="ser_alter_")
    try:
        stage1 = os.path.join(tmpdir, "stage1.wav")
        _run([ffmpeg, "-y", "-hide_banner", "-i", src,
              "-af", chain, "-ar", "48000", "-ac", "1", stage1])

        current = stage1
        if stretch is not None and abs(stretch - 1.0) > 1e-6:
            stage2 = os.path.join(tmpdir, "stage2.wav")
            _run([ffmpeg, "-y", "-hide_banner", "-i", current,
                  "-filter:a", "atempo=%.4f" % stretch, "-ar", "48000", "-ac", "1", stage2])
            current = stage2

        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        if lufs is not None:
            # Normalize into a temp target, then move into place.
            norm = os.path.join(tmpdir, "norm.wav")
            AP.normalize(ffmpeg, current, norm, lufs=lufs, tp=tp)
            shutil.move(norm, dst)
        else:
            shutil.copy(current, dst)

        after = IA.analyze(dst, ffmpeg)
        return {
            "src": os.path.abspath(src), "dst": os.path.abspath(dst),
            "offsets": offsets, "amount": amount,
            "filter": chain, "tempo_factor": stretch,
            "before": {k: before[k] for k in
                       ("duration_ms", "lufs", "spectral_centroid_hz",
                        "spectral_flatness", "quality")} if "quality" in before else
                      {k: before[k] for k in
                       ("duration_ms", "lufs", "spectral_centroid_hz", "spectral_flatness")},
            "after": {k: after[k] for k in
                      ("duration_ms", "lufs", "spectral_centroid_hz",
                       "spectral_flatness", "quality")} if "quality" in after else
                     {k: after[k] for k in
                      ("duration_ms", "lufs", "spectral_centroid_hz", "spectral_flatness")},
            "quality_before": IA.quality_score(before),
            "quality_after": IA.quality_score(after),
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Apply natural-language offsets to a sound (deterministic DSP).",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("src", help="input audio file")
    ap.add_argument("phrases", nargs="*", help="free-text offsets, e.g. 更亮 更长 or brighter")
    ap.add_argument("--out", required=True, help="output WAV path")
    ap.add_argument("--amount", type=float, default=1.0,
                    help="strength multiplier (default 1.0)")
    ap.add_argument("--brighter", action="store_true")
    ap.add_argument("--darker", action="store_true")
    ap.add_argument("--longer", action="store_true")
    ap.add_argument("--shorter", action="store_true")
    ap.add_argument("--soften", action="store_true")
    ap.add_argument("--louder", action="store_true")
    ap.add_argument("--reverb", action="store_true")
    ap.add_argument("--punchy", action="store_true")
    ap.add_argument("--lufs", type=float, default=None,
                    help="optionally EBU R128 normalize the result")
    ap.add_argument("--tp", type=float, default=-1.5)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)

    offsets = parse_offsets(args.phrases)
    for attr, name in (("brighter", "brighter"), ("darker", "darker"),
                       ("longer", "longer"), ("shorter", "shorter"),
                       ("soften", "softer"), ("louder", "louder"),
                       ("reverb", "reverb"), ("punchy", "punchy")):
        if getattr(args, attr) and name not in offsets:
            offsets.append(name)
    if not offsets:
        print(json.dumps({"error": "no offsets given (e.g. --brighter or 更亮)"}),
              file=sys.stderr)
        return 2

    result = alter(args.src, args.out, offsets, args.amount, args.ffmpeg,
                   lufs=args.lufs, tp=args.tp)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
