#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Post-process SFX: loudness normalization (EBU R128) + multi-format export.

Two things every SFX pipeline eventually needs, consolidated here so the caller
does not hand-roll ffmpeg:

  normalize  Two-pass EBU R128 loudness normalization (ITU-R BS.1770 via
             ffmpeg's `loudnorm`), targeting an integrated LUFS + true-peak
             ceiling. Use this when the synth's own LUFS estimate drifts, or to
             unify a mixed bag of clips to one loudness.

  convert    Re-encode one file or a whole directory to wav/ogg/mp3/flac,
             optionally normalized first.

  tag        Write provenance metadata (license / source / id) into a file or
             a whole directory without re-encoding, so delivered clips stay
             auditable after they leave the library.

Examples:
  # Normalize one clip to -16 LUFS / -1.5 dBTP, keep WAV
  python scripts/audio_post.py normalize in.wav --lufs -16 --tp -1.5

  # Normalize + export an OGG (q5) for a mobile delivery folder
  python scripts/audio_post.py convert in.wav --to ogg --normalize --lufs -16

  # Batch: normalize+convert every wav in a folder to ogg into ./out
  python scripts/audio_post.py convert ./master --to ogg --out ./delivery \
         --normalize --lufs -16

  # Stamp provenance into a delivered clip (stream copy, no re-encode)
  python scripts/audio_post.py tag clip.ogg --license commercial_safe \
         --source procedural_bank --id ui_click_confirm

ffmpeg is required (on PATH or --ffmpeg). No Python deps beyond the stdlib.
"""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile


def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s\n%s" % (" ".join(cmd), r.stderr[-800:]))
    return r.stderr


def measure_loudness(ffmpeg, path):
    """Return (integrated_lufs, true_peak_dbtp) via ffmpeg loudnorm analysis."""
    m = measure_loudness_full(ffmpeg, path)
    return m["input_i"], m["input_tp"]


def measure_loudness_full(ffmpeg, path):
    """Return every measured_* field loudnorm reports in pass 1.

    Passing the REAL measured LRA / threshold / offset into pass 2 is what makes
    the two-pass method accurate. Earlier versions fed the target LRA back as
    `measured_LRA` and hardcoded `measured_thresh=-70` — that biases the result
    whenever the source's loudness range or gating threshold differs.
    """
    err = _run([ffmpeg, "-hide_banner", "-i", path, "-af",
                "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"])
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not m:
        raise RuntimeError("could not parse loudnorm output for %s" % path)
    j = json.loads(m.group(0))
    out = {}
    for key in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset"):
        try:
            out[key] = float(j[key])
        except (KeyError, TypeError, ValueError):
            out[key] = None
    return out


# ITU-R BS.1770 K-weighting biquad coefficients (48k), same as synth_multitimer.
_K_B0 = "1.53512485958697"


# alimiter's limit parameter is a sample-domain ceiling; true peak (inter-sample
# reconstructed) exceeds it by roughly this much on short/22.05 kHz clips.
# Instead of chasing it per-clip, pre-compensate the limit by this constant and
# let the short-clip correction loop tighten the residual.
TP_LIMITER_OVERSHOOT_DB = 1.5


def measure_peak_db(ffmpeg, path):
    """Sample-domain peak level in dBFS via astats (works on any clip length)."""
    err = _run([ffmpeg, "-hide_banner", "-i", path, "-af",
                "astats=metadata=0:reset=0", "-f", "null", "-"])
    m = re.findall(r"Peak level dB:\s*([-\d.]+|inf)", err)
    if not m or m[-1] == "inf":
        return None
    return float(m[-1])


def _remove_dc(ffmpeg, path):
    """Remove DC offset introduced by asymmetric limiting.

    alimiter shaving a waveform that is not peak-symmetric inverts the
    asymmetry into a DC component (measured ~0.08 on a 114 ms click). A 25 Hz
    highpass kills it without touching anything musically relevant in an SFX.
    """
    tmp = path + ".dc.wav"
    _run([ffmpeg, "-y", "-v", "error", "-i", path, "-af",
          "highpass=f=25:width_type=q:width=1.0", tmp])
    os.replace(tmp, path)
    return path


def _decode_mono(ffmpeg, path, max_sec=None):
    """Decode a clip to mono f32 samples (bounded length for DC measurement)."""
    import struct
    af = []
    if max_sec:
        af = ["-t", str(max_sec)]
    p = subprocess.run([ffmpeg, "-v", "error", "-i", path] + af +
                       ["-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                       capture_output=True)
    if p.returncode != 0:
        return [], 16000
    raw = p.stdout
    n = len(raw) // 4
    if n == 0:
        return [], 16000
    return list(struct.unpack("<%df" % n, raw[:n * 4])), 16000


def _remove_dc_if_needed(ffmpeg, path, threshold=0.001):
    """Only rewrite when a real DC offset exists (avoids double encode)."""
    sig, _sr = _decode_mono(ffmpeg, path, max_sec=0.25)
    if not sig:
        return path
    mean = abs(sum(sig) / len(sig))
    if mean > threshold:
        return _remove_dc(ffmpeg, path)
    return path


def _short_loop(ffmpeg, dst, lufs, tp, limit, max_passes=4):
    """Bounded corrective passes chasing LUFS towards target with TP ceiling.

    Never *removes* loudness unless TP is over: the limiter is the enforcement
    of TP, gain is the enforcement of LUFS. A clip whose source peak already
    sits above the TP-compensated limit cannot physically reach the LUFS target
    — the loop converges to the ceiling and stops (no oscillation).
    """
    for _ in range(max_passes):
        now_lufs = measure_short_lufs(ffmpeg, dst)
        now_tp = measure_loudness_full(ffmpeg, dst).get("input_tp")
        ok_lufs = (now_lufs is not None and math.isfinite(now_lufs)
                   and abs(float(lufs) - now_lufs) < 0.5)
        ok_tp = (now_tp is not None and math.isfinite(now_tp)
                 and now_tp <= float(tp) + 0.1)
        if (ok_lufs and ok_tp) or abs(float(lufs) - (now_lufs or float(lufs))) < 0.05:
            break
        # LUFS-driven gain; never negative-looking-because-of-TP unless TP over
        lufs_adj = float(lufs) - now_lufs if now_lufs is not None else 0.0
        if now_tp is not None and math.isfinite(now_tp) and now_tp > float(tp) + 0.1:
            lufs_adj = min(lufs_adj, float(tp) + 0.1 - now_tp)  # pull TP back
        if abs(lufs_adj) < 0.05:
            break
        tmp = dst + ".adj.wav"
        _run([ffmpeg, "-y", "-v", "error", "-i", dst, "-af",
              "volume=%+.3fdB,alimiter=limit=%.5f:level=false" % (lufs_adj, limit),
              tmp])
        os.replace(tmp, dst)


def measure_short_lufs(ffmpeg, path):
    """K-weighted RMS loudness for clips too short for loudnorm's 400ms gate.

    loudnorm returns input_i=-inf for UI ticks (<400ms) even when audible —
    that would make verification report a false failure. Apply the same two
    BS.1770 biquads via ffmpeg and read astats RMS level: LUFS ≈ RMS_dB - 0.691.
    """
    k1 = ("biquad=b0=1.53512485958697:b1=-2.69169618940638:b2=1.19839281085285:"
          "a0=1:a1=-1.69065929318241:a2=0.73248077421585")
    k2 = ("biquad=b0=1:b1=-2:b2=1:a0=1:a1=-1.99004745483398:"
          "a2=0.99007225036621")
    # The biquad coefficients are designed for 48 kHz. Applying them straight
    # to a 22.05 kHz source shifts the K-weighting curve and biases short-clip
    # LUFS by several dB, so resample to 48 kHz before filtering.
    err = _run([ffmpeg, "-hide_banner", "-i", path, "-af",
                "aresample=48000," + k1 + "," + k2 +
                ",astats=metadata=0:reset=0", "-f", "null", "-"])
    m = re.findall(r"RMS level dB:\s*([-\d.]+|inf)", err)
    if not m or m[-1] == "inf":
        return None
    return float(m[-1]) - 0.691


def normalize(ffmpeg, src, dst, lufs=-16.0, tp=-1.5, lra=11.0):
    """Two-pass EBU R128 normalize src -> dst (same container as dst extension)."""
    m = measure_loudness_full(ffmpeg, src)

    # Clips shorter than loudnorm's 400 ms gate report input_i=-inf. Feeding
    # -70 as measured_I into pass 2 applies a huge gain that the true-peak
    # ceiling immediately clips, landing several dB away from the target.
    # For those clips measure K-weighted short LUFS at 48 kHz and apply a
    # plain gain capped by the source's true peak.
    mi = m.get("input_i")
    if mi is None or not math.isfinite(mi):
        # Clips shorter than loudnorm's 400 ms gate report input_i=-inf even
        # when clearly audible. loudnorm's *true-peak* output is still valid
        # for them, so we can use it as a constraint. Feed -70 as measured_I
        # into pass 2 and you get the reverse problem: pass 2 applies a huge
        # gain that its own true-peak ceiling immediately clips, landing
        # several dB off. Instead: measure K-weighted short LUFS at 48 kHz,
        # apply plain gain, and confine true peak with a limiter whose limit
        # is pre-compensated for the ~1.5 dB inter-sample overshoot that
        # sample-domain limiters exhibit at 22.05 kHz.
        short = measure_short_lufs(ffmpeg, src)
        if short is not None and math.isfinite(short):
            # Gain is purely LUFS-driven; the limiter (below the TP target by
            # the measured overshoot) is what enforces the true-peak ceiling
            # by shaving peaks. Capping the gain beforehand would land LUFS
            # below target — old code did exactly that and under-shoot by ~6dB.
            tp_comp = float(tp) - TP_LIMITER_OVERSHOOT_DB
            limit = 10 ** (tp_comp / 20.0)
            gain = float(lufs) - float(short)
            af = "volume=%+.3fdB,alimiter=limit=%.5f:level=false" % (gain, limit)
            _run([ffmpeg, "-y", "-v", "error", "-i", src, "-af", af, dst])
            _short_loop(ffmpeg, dst, lufs, tp, limit)
            _remove_dc_if_needed(ffmpeg, dst)
            return dst

    def num(v, default):
        # loudnorm emits "-inf" for silent material; ffmpeg rejects it as a param.
        return default if v is None or not math.isfinite(v) else round(v, 2)

    measured_i = num(m["input_i"], -70.0)
    measured_tp = num(m["input_tp"], tp)
    measured_lra = num(m["input_lra"], lra)
    measured_thresh = num(m["input_thresh"], -70.0)
    # pass 2 expects `offset` = negative of the measured target_offset.
    offset = -num(m["target_offset"], 0.0)
    # Pass 2: linear=true keeps dynamics; fall back to dynamic if linear is unsafe.
    af = (
        "loudnorm=I=%s:TP=%s:LRA=%s:measured_I=%s:measured_TP=%s:"
        "measured_LRA=%s:measured_thresh=%s:offset=%s:linear=true"
        % (lufs, tp, lra, measured_i, measured_tp,
           measured_lra, measured_thresh, offset)
    )
    err = subprocess.run([ffmpeg, "-y", "-hide_banner", "-i", src, "-af", af, dst],
                         capture_output=True, text=True)
    if err.returncode != 0:
        af2 = "loudnorm=I=%s:TP=%s:LRA=%s" % (lufs, tp, lra)
        _run([ffmpeg, "-y", "-hide_banner", "-i", src, "-af", af2, dst])
    _remove_dc_if_needed(ffmpeg, dst)
    return dst


CODECS = {
    "wav":  [],  # inherit (PCM)
    "ogg":  ["-c:a", "libvorbis", "-q:a", "5"],
    "mp3":  ["-c:a", "libmp3lame", "-q:a", "4"],
    "flac": ["-c:a", "flac"],
}


def convert(ffmpeg, src, dst, to):
    codec = CODECS[to]
    _run([ffmpeg, "-y", "-hide_banner", "-i", src] + codec + [dst])
    return dst


def tag(ffmpeg, src, dst=None, license=None, source=None, sid=None,
        title=None, artist=None, comment=None, metadata=None):
    """Write provenance metadata with stream copy (no audible change).

    Both `comment` and `description` carry the same `key=value` string so the
    tags survive formats that expose only one of the two fields (OGG/MP3/WAV).
    """
    dst = dst or _with_suffix(src, "_tag")
    in_place = os.path.abspath(dst) == os.path.abspath(src)
    if in_place:
        tmp = dst + ".tag_tmp" + os.path.splitext(dst)[1]
    else:
        tmp = dst
    parts = []
    for key, value in (("license", license), ("source", source), ("id", sid)):
        if value:
            parts.append("%s=%s" % (key, value))
    if comment:
        parts.append(comment)
    for key, value in (metadata or {}).items():
        parts.append("%s=%s" % (key, value))
    prov = "; ".join(parts)
    cmd = [ffmpeg, "-y", "-hide_banner", "-i", src, "-c", "copy"]
    if title:
        cmd += ["-metadata", "title=" + str(title)]
    if artist:
        cmd += ["-metadata", "artist=" + str(artist)]
    if prov:
        cmd += ["-metadata", "comment=" + prov,
                "-metadata", "description=" + prov]
    cmd.append(tmp)
    _run(cmd)
    if in_place:
        os.replace(tmp, dst)
    return dst


def _target_ext(path):
    return os.path.splitext(path)[1].lower().lstrip(".")


def cmd_normalize(args):
    dst = args.out or _with_suffix(args.src, "_norm")
    normalize(args.ffmpeg, args.src, dst, args.lufs, args.tp)
    l, tp = measure_loudness(args.ffmpeg, dst)
    print(json.dumps({"normalized": True, "src": args.src, "dst": os.path.abspath(dst),
                      "lufs": round(l, 2), "true_peak": round(tp, 2),
                      "target_lufs": args.lufs}, ensure_ascii=False))
    return 0


def _with_suffix(src, suffix):
    root, ext = os.path.splitext(src)
    return root + suffix + ext


def cmd_convert(args):
    to = args.to.lower()
    if to not in CODECS:
        print(json.dumps({"error": "unsupported --to %s (use %s)" %
                          (to, "/".join(CODECS))}), file=sys.stderr)
        return 2

    # Collect inputs: a single file or every audio file in a directory.
    if os.path.isdir(args.src):
        exts = (".wav", ".ogg", ".mp3", ".flac")
        inputs = [os.path.join(args.src, f) for f in sorted(os.listdir(args.src))
                  if f.lower().endswith(exts)]
        out_dir = args.out or args.src
        os.makedirs(out_dir, exist_ok=True)
    else:
        inputs = [args.src]
        out_dir = args.out

    results = []
    for src in inputs:
        stem = os.path.splitext(os.path.basename(src))[0]
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
            dst = os.path.join(out_dir, stem + "." + to)
        else:
            dst = os.path.splitext(src)[0] + "." + to

        work = src
        if args.normalize:
            tmp = os.path.join(tempfile.gettempdir(), stem + "_norm." + _target_ext(src))
            normalize(args.ffmpeg, src, tmp, args.lufs, args.tp)
            work = tmp
        convert(args.ffmpeg, work, dst, to)
        if args.normalize and work != src:
            try:
                os.remove(work)
            except OSError:
                pass
        results.append(os.path.abspath(dst))

    print(json.dumps({"converted": len(results), "to": to,
                      "normalized": bool(args.normalize), "files": results},
                     ensure_ascii=False))
    return 0


def cmd_tag(args):
    if os.path.isdir(args.src):
        exts = (".wav", ".ogg", ".mp3", ".flac")
        inputs = [os.path.join(args.src, f) for f in sorted(os.listdir(args.src))
                  if f.lower().endswith(exts)]
        out_dir = args.out or args.src
        os.makedirs(out_dir, exist_ok=True)
        destinations = [os.path.join(out_dir, os.path.basename(p)) if args.out else p
                        for p in inputs]
    else:
        inputs = [args.src]
        destinations = [args.out or _with_suffix(args.src, "_tag")]

    results = []
    for src, dst in zip(inputs, destinations):
        tag(args.ffmpeg, src, dst, license=args.license, source=args.source,
            sid=args.id, title=args.title, artist=args.artist,
            comment=args.comment)
        results.append(os.path.abspath(dst))
    print(json.dumps({"tagged": len(results), "files": results},
                     ensure_ascii=False))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="SFX loudness normalize + format export (ffmpeg).")
    ap.add_argument("--ffmpeg", default="ffmpeg", help="ffmpeg binary (default: on PATH)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("normalize", help="Two-pass EBU R128 normalize a single file")
    n.add_argument("src")
    n.add_argument("--out", default=None)
    n.add_argument("--lufs", type=float, default=-16.0)
    n.add_argument("--tp", type=float, default=-1.5)
    n.set_defaults(func=cmd_normalize)

    c = sub.add_parser("convert", help="Convert a file or directory to wav/ogg/mp3/flac")
    c.add_argument("src", help="Input file or directory")
    c.add_argument("--to", required=True, choices=list(CODECS))
    c.add_argument("--out", default=None, help="Output file (single) or directory (batch)")
    c.add_argument("--normalize", action="store_true", help="EBU R128 normalize before export")
    c.add_argument("--lufs", type=float, default=-16.0)
    c.add_argument("--tp", type=float, default=-1.5)
    c.set_defaults(func=cmd_convert)

    t = sub.add_parser("tag", help="Stamp license/source/id metadata (stream copy)")
    t.add_argument("src", help="Input file or directory")
    t.add_argument("--out", default=None, help="Output file/dir (default: in place with _tag)")
    t.add_argument("--license", default=None)
    t.add_argument("--source", default=None)
    t.add_argument("--id", default=None, dest="id")
    t.add_argument("--title", default=None)
    t.add_argument("--artist", default=None)
    t.add_argument("--comment", default=None)
    t.set_defaults(func=cmd_tag)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
