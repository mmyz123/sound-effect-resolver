#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert sound effects between every common audio format, with honest capability reporting.

`audio_post.py convert` covers the four delivery workhorses (wav/ogg/mp3/flac).
This tool is the full-format front door: one registry of extensions -> ffmpeg
encoder/muxer options, a `list` command that reports which formats this exact
ffmpeg build can actually write, and a `probe` command to inspect a source.

Design rules:
  - No fabricated support. `list` *runs* `ffmpeg -encoders/-muxers` and marks a
    format unavailable when its codec/muxer is missing in the local build.
  - Codec-first, extension-second. `.m4a` / `.mp4` / `.aac` map to the right
    container + codec instead of letting ffmpeg guess from a bare extension.
  - Quality knobs are uniform: --bitrate for lossy, --quality for VBR/PCM depth,
    --sample-rate / --channels for delivery constraints.
  - Batch by directory with deterministic ordering and a JSON manifest, same
    non-destructive convention as the rest of the tool set: never overwrite the
    source, write into --out or a sibling directory.

Examples:
  python scripts/convert_format.py list
  python scripts/convert_format.py list --json
  python scripts/convert_format.py probe in.wav
  python scripts/convert_format.py convert in.wav --to opus --out out.opus
  python scripts/convert_format.py convert in.wav --to m4a --bitrate 192k
  python scripts/convert_format.py convert ./master --to mp3 --out ./delivery --bitrate 256k
  python scripts/convert_format.py convert in.wav --to flac --sample-rate 48000 --channels 1

Only the Python stdlib + ffmpeg are required.
"""

import argparse
import json
import os
import subprocess
import sys


# ext -> (codec args, category, note). Codec args are the base recipe; --bitrate
# / --quality are layered on top by _quality_args().
FORMATS = {
    "wav":  (["-c:a", "pcm_s16le"], "lossless", "16-bit PCM, universal"),
    "wav16": (["-c:a", "pcm_s16le"], "lossless", "16-bit PCM"),
    "wav24": (["-c:a", "pcm_s24le"], "lossless", "24-bit PCM, production master"),
    "wav32": (["-c:a", "pcm_s32le"], "lossless", "32-bit PCM"),
    "wavf": (["-c:a", "pcm_f32le"], "lossless", "32-bit float PCM"),
    "flac": (["-c:a", "flac", "-compression_level", "8"], "lossless", "lossless compressed"),
    "alac": (["-c:a", "alac", "-movflags", "+faststart"], "lossless", "Apple Lossless in MP4"),
    "wv":   (["-c:a", "wavpack"], "lossless", "WavPack"),
    "tta":  (["-c:a", "tta"], "lossless", "True Audio lossless"),
    "aiff": (["-c:a", "pcm_s16be"], "lossless", "AIFF big-endian PCM"),
    "aif":  (["-c:a", "pcm_s16be"], "lossless", "AIFF alias"),
    "au":   (["-c:a", "pcm_s16be"], "lossless", "Sun/Unix AU"),
    "caf":  (["-c:a", "pcm_s16le"], "lossless", "Apple CAF"),
    "mp3":  (["-c:a", "libmp3lame", "-q:a", "2"], "lossy", "MPEG-1 Layer III, VBR"),
    "ogg":  (["-c:a", "libvorbis", "-q:a", "5"], "lossy", "Ogg Vorbis"),
    "oga":  (["-c:a", "libvorbis", "-q:a", "5"], "lossy", "Ogg Vorbis alias"),
    "opus": (["-c:a", "libopus", "-vbr", "on"], "lossy", "Opus in Ogg container"),
    "m4a":  (["-c:a", "aac", "-movflags", "+faststart"], "lossy", "AAC in MP4, iTunes-style"),
    "mp4":  (["-c:a", "aac", "-movflags", "+faststart"], "lossy", "AAC in MP4"),
    "m4b":  (["-c:a", "aac", "-movflags", "+faststart"], "lossy", "AAC audiobook MP4"),
    "aac":  (["-c:a", "aac", "-f", "adts"], "lossy", "AAC ADTS raw stream"),
    "wma":  (["-c:a", "wmav2"], "lossy", "Windows Media Audio 2"),
    "asf":  (["-c:a", "wmav2"], "lossy", "WMA in ASF container"),
    "mp2":  (["-c:a", "libtwolame"], "lossy", "MPEG-1 Layer II"),
    "ac3":  (["-c:a", "ac3"], "lossy", "Dolby Digital"),
    "dts":  (["-c:a", "dts"], "lossy", "DTS (encoder often absent)"),
    "amr":  (["-c:a", "libopencore_amrnb"], "lossy", "AMR narrowband, mobile"),
    "spx":  (["-c:a", "libspeex"], "lossy", "Speex, low-bitrate voice"),
    "webm": (["-c:a", "libopus"], "lossy", "Opus in WebM"),
    "mka":  (["-c:a", "libopus"], "lossy", "Opus in Matroska"),
    "3gp":  (["-c:a", "aac"], "lossy", "AAC in 3GPP container"),
    "ts":   (["-c:a", "aac"], "lossy", "AAC in MPEG-TS"),
}

# Extension aliases that should resolve to a canonical registry key.
ALIASES = {"wave": "wav", "alac": "alac", "m4a": "m4a", "m4b": "m4b"}

# Container required for each output extension. None lets ffmpeg infer it.
CONTAINER = {
    "aac": "adts", "3gp": "3gp", "ts": "mpegts", "asf": "asf", "wma": "asf",
    "m4a": "ipod", "m4b": "ipod", "mp4": "mp4", "alac": "ipod",
    "webm": "webm", "mka": "matroska", "ogg": "ogg", "oga": "ogg",
    "opus": "ogg", "spx": "ogg", "amr": "amr", "flac": "flac",
    "wav": "wav", "wav16": "wav", "wav24": "wav", "wav32": "wav", "wavf": "wav",
    "aiff": "aiff", "aif": "aiff", "au": "au", "caf": "caf", "wv": "wv",
    "tta": "tta", "mp3": "mp3", "mp2": "mp2", "ac3": "ac3", "dts": "dts",
}

# Hard codec constraints: some encoders refuse any other sample rate / channel
# count. Applying them automatically (and reporting them in `list`) avoids a
# cryptic "Could not open encoder" failure that looks like a broken converter.
CONSTRAINTS = {
    "amr": {"sample_rate": 8000, "channels": 1},  # AMR-NB is 8 kHz mono only
}

AUDIO_EXTS = tuple(sorted(set(list(FORMATS) + [
    "wave", "ogg", "oga", "mp3", "wav", "flac", "m4a", "aac", "opus",
])))


def run(cmd, capture=True):
    return subprocess.run(cmd, capture_output=capture, text=capture,
                          shell=False)


def ffmpeg_bin(args):
    return getattr(args, "ffmpeg", None) or "ffmpeg"


def _capabilities(ffmpeg):
    """Query this ffmpeg build once: return (encoders set, muxers set)."""
    enc, mux = set(), set()
    try:
        r = run([ffmpeg, "-hide_banner", "-encoders"])
        if r.returncode == 0:
            for line in (r.stdout or "").splitlines():
                bits = line.split()
                if len(bits) >= 2 and bits[0].startswith("A"):
                    enc.add(bits[1])
    except OSError:
        pass
    try:
        r = run([ffmpeg, "-hide_banner", "-muxers"])
        if r.returncode == 0:
            for line in (r.stdout or "").splitlines():
                bits = line.split()
                if len(bits) >= 2 and bits[0].startswith("E"):
                    mux.add(bits[1])
    except OSError:
        pass
    return enc, mux


def _codecs_of(recipe):
    return [recipe[i + 1] for i, v in enumerate(recipe) if v == "-c:a" and i + 1 < len(recipe)]


def availability(ffmpeg):
    """Return {ext: {codec, muxer, available, reason}} for every format."""
    enc, mux = _capabilities(ffmpeg)
    out = {}
    for ext, (recipe, category, note) in FORMATS.items():
        codecs = _codecs_of(recipe)
        muxer = CONTAINER.get(ext)
        missing = [c for c in codecs if c not in enc]
        if muxer and muxer not in mux:
            missing.append("muxer:" + muxer)
        out[ext] = {
            "extension": ext, "category": category, "note": note,
            "codec": "+".join(codecs) if codecs else "inherit",
            "muxer": muxer or "auto",
            "constraints": CONSTRAINTS.get(ext, {}),
            "available": not missing and bool(mux),
            "reason": ("missing " + ", ".join(missing)) if missing else
                      ("ffmpeg not found" if not mux else ""),
        }
    return out


def canonical_ext(value):
    ext = value.strip().lower().lstrip(".")
    if ext in FORMATS:
        return ext
    if ext in ALIASES:
        return ALIASES[ext]
    return None


def _quality_args(args, recipe, ext):
    out = list(recipe)
    category = FORMATS[ext][1]
    # Explicit bitrate wins over quality; applies to lossy codecs only.
    if args.bitrate:
        if category == "lossless":
            raise ValueError("--bitrate has no meaning for lossless %s" % ext)
        out = [a for a in out if a not in ("-q:a", "2", "5")]
        out += ["-b:a", args.bitrate]
    elif args.quality is not None:
        q = int(args.quality)
        if category == "lossless" and ext.startswith("flac"):
            if not 0 <= q <= 12:
                raise ValueError("flac quality must be 0-12 (compression level)")
            out[out.index("-compression_level") + 1] = str(q)
        elif category == "lossless":
            raise ValueError("--quality not supported for %s" % ext)
        else:
            out = [a for a in out if a not in ("-q:a", "2", "5")]
            out += ["-q:a", str(q)]
    return out


def _source_args(args, ext):
    """Build -ar/-ac args, enforcing hard codec constraints when not overridden.

    If the caller sets an incompatible rate explicitly we pass it through (and
    ffmpeg will report the real error) rather than silently ignoring intent.
    """
    forced = CONSTRAINTS.get(ext, {})
    sr = args.sample_rate or forced.get("sample_rate")
    ch = args.channels or forced.get("channels")
    parts = []
    if sr:
        parts += ["-ar", str(sr)]
    if ch:
        parts += ["-ac", str(ch)]
    return parts


def convert_one(ffmpeg, src, dst, ext, args):
    if not os.path.isfile(src):
        raise ValueError("source not found: %s" % src)
    recipe = _quality_args(args, FORMATS[ext][0], ext)
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", src]
    cmd += _source_args(args, ext)
    cmd += recipe
    muxer = CONTAINER.get(ext)
    if muxer:
        cmd += ["-f", muxer]
    cmd.append(dst)
    r = run(cmd)
    if r.returncode != 0:
        msg = (r.stderr or "").strip()[-500:]
        raise RuntimeError("ffmpeg failed for %s -> %s: %s" % (src, dst, msg))
    return {"src": os.path.abspath(src), "dst": os.path.abspath(dst),
            "format": ext, "bytes": os.path.getsize(dst)}


def collect_inputs(src):
    if os.path.isdir(src):
        return [os.path.join(src, f) for f in sorted(os.listdir(src))
                if f.lower().endswith(AUDIO_EXTS)]
    return [src]


def cmd_list(args):
    ffmpeg = ffmpeg_bin(args)
    table = availability(ffmpeg)
    if args.format:
        ext = canonical_ext(args.format)
        if not ext or ext not in table:
            print(json.dumps({"error": "unsupported format: %s" % args.format}),
                  file=sys.stderr)
            return 2
        print(json.dumps(table[ext], ensure_ascii=False, indent=2))
        return 0
    ok = sorted(k for k, v in table.items() if v["available"])
    bad = sorted(k for k, v in table.items() if not v["available"])
    if args.json:
        print(json.dumps({"ffmpeg": ffmpeg, "count": len(ok),
                          "formats": table}, ensure_ascii=False, indent=2))
    else:
        print("Supported audio formats on this ffmpeg build (%d):" % len(ok))
        for ext in ok:
            info = table[ext]
            print("  %-6s %-9s %s (%s)" %
                  (ext, info["category"], info["note"], info["codec"]))
        if bad:
            print("Not available in this build (%d): %s" %
                  (len(bad), ", ".join("%s [%s]" % (e, table[e]["reason"])
                                       for e in bad)))
    return 0


def cmd_probe(args):
    ffmpeg = ffmpeg_bin(args)
    ffprobe = args.ffprobe or ("ffprobe" if ffmpeg == "ffmpeg" else
                               os.path.join(os.path.dirname(ffmpeg), "ffprobe"))
    if not os.path.isfile(args.src):
        print(json.dumps({"error": "source not found: %s" % args.src}),
              file=sys.stderr)
        return 2
    r = run([ffprobe, "-v", "error", "-show_entries",
             "format=format_name,duration,bit_rate:stream=codec_name,"
             "sample_rate,channels,bits_per_sample", "-of", "json", args.src])
    if r.returncode != 0 or not r.stdout:
        # Honest fallback: no ffprobe -> report what we can derive from the name.
        ext = os.path.splitext(args.src)[1].lower().lstrip(".")
        print(json.dumps({"file": args.src, "extension": ext,
                          "probe": "unavailable", "reason": "ffprobe failed"},
                         ensure_ascii=False, indent=2))
        return 0
    info = json.loads(r.stdout)
    stream = (info.get("streams") or [{}])[0]
    fmt = info.get("format") or {}
    print(json.dumps({
        "file": os.path.abspath(args.src),
        "extension": os.path.splitext(args.src)[1].lower().lstrip("."),
        "codec": stream.get("codec_name"),
        "sample_rate": stream.get("sample_rate"),
        "channels": stream.get("channels"),
        "bits_per_sample": stream.get("bits_per_sample"),
        "duration_sec": fmt.get("duration"),
        "bit_rate": fmt.get("bit_rate"),
        "container": fmt.get("format_name"),
    }, ensure_ascii=False, indent=2))
    return 0


def cmd_convert(args):
    ffmpeg = ffmpeg_bin(args)
    ext = canonical_ext(args.to)
    if not ext:
        print(json.dumps({"error": "unsupported --to %s; run `list` to see formats" % args.to}),
              file=sys.stderr)
        return 2
    avail = availability(ffmpeg).get(ext, {})
    if not avail.get("available"):
        print(json.dumps({"error": "format %s unavailable in this ffmpeg build: %s" %
                          (ext, avail.get("reason", "unknown"))}), file=sys.stderr)
        return 3

    inputs = collect_inputs(args.src)
    if not inputs:
        print(json.dumps({"error": "no audio files found: %s" % args.src}),
              file=sys.stderr)
        return 2

    is_dir = os.path.isdir(args.src)
    out_dir = args.out if is_dir else None
    results = []
    for src in inputs:
        stem = os.path.splitext(os.path.basename(src))[0]
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            dst = os.path.join(out_dir, stem + "." + ext)
        elif args.out:
            dst = args.out
            parent = os.path.dirname(os.path.abspath(dst))
            if parent:
                os.makedirs(parent, exist_ok=True)
        else:
            dst = os.path.splitext(src)[0] + "." + ext
        if os.path.abspath(dst) == os.path.abspath(src):
            print(json.dumps({"error": "refusing to overwrite source: %s" % src}),
                  file=sys.stderr)
            return 4
        if os.path.exists(dst) and not args.overwrite:
            print(json.dumps({"error": "output exists (use --overwrite): %s" % dst}),
                  file=sys.stderr)
            return 5
        if args.dry_run:
            results.append({"src": os.path.abspath(src),
                            "dst": os.path.abspath(dst), "dry_run": True})
            continue
        results.append(convert_one(ffmpeg, src, dst, ext, args))

    report = {"converted": len(results), "format": ext,
              "dry_run": bool(args.dry_run),
              "bitrate": args.bitrate, "quality": args.quality,
              "sample_rate": args.sample_rate, "channels": args.channels,
              "files": results}
    if args.manifest:
        path = args.manifest
        manifest_parent = os.path.dirname(os.path.abspath(path))
        if manifest_parent:
            os.makedirs(manifest_parent, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("src,dst,format,bytes\n")
            for r in results:
                fh.write("%s,%s,%s,%s\n" % (r.get("src", ""), r.get("dst", ""),
                                             ext, r.get("bytes", "")))
        report["manifest"] = os.path.abspath(path)
    print(json.dumps(report, ensure_ascii=False))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(
        description="Convert sound effects between all common audio formats (ffmpeg).")
    ap.add_argument("--ffmpeg", default="ffmpeg", help="ffmpeg binary (default: on PATH)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    li = sub.add_parser("list", help="List supported formats and local availability")
    li.add_argument("--format", help="Detail one format extension")
    li.add_argument("--json", action="store_true")
    li.set_defaults(func=cmd_list)

    pr = sub.add_parser("probe", help="Inspect source codec/sample rate/channels")
    pr.add_argument("src")
    pr.add_argument("--ffprobe", default=None)
    pr.set_defaults(func=cmd_probe)

    cv = sub.add_parser("convert", help="Convert a file or every audio file in a directory")
    cv.add_argument("src", help="Input file or directory")
    cv.add_argument("--to", required=True, help="Target extension (run `list` for choices)")
    cv.add_argument("--out", default=None, help="Output file (single) or directory (batch)")
    cv.add_argument("--bitrate", default=None, help="Constant bitrate, e.g. 192k (lossy)")
    cv.add_argument("--quality", type=int, default=None,
                    help="VBR quality 0-9 (lossy) or FLAC compression 0-12")
    cv.add_argument("--sample-rate", type=int, default=None, help="Output sample rate in Hz")
    cv.add_argument("--channels", type=int, default=None, help="Output channel count")
    cv.add_argument("--overwrite", action="store_true", help="Replace existing output")
    cv.add_argument("--dry-run", action="store_true", help="Plan without writing files")
    cv.add_argument("--manifest", default=None, help="Write a CSV action manifest")
    cv.set_defaults(func=cmd_convert)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
