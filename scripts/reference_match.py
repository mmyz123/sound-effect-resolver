#!/usr/bin/env python3
"""Match a target clip to a reference's loudness and coarse spectral envelope.

Three wide EQ bands plus integrated loudness. This is intentionally not a
learned EQ inverse: it makes a clip sit in the same sonic neighbourhood, and
says so in the report. ffmpeg is required; everything else is stdlib/numpy.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inspect_audio as IA  # noqa: E402
import audio_post as AP  # noqa: E402


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _gain_map(ref, tgt, max_db):
    out = {}
    for key, rv in (ref.get("bands") or {}).items():
        tv = (tgt.get("bands") or {}).get(key, 0.0)
        if tv < 1e-5 or rv < 1e-5:
            out[key] = 0.0
        else:
            out[key] = round(_clamp(10 * math.log10(rv / tv), -max_db, max_db), 2)
    return out


def match(reference, target, out, ffmpeg="ffmpeg", max_db=6.0, loudness=True):
    if not os.path.exists(reference) or not os.path.exists(target):
        return {"ok": False, "error": "FILE_NOT_FOUND"}
    rf = IA.analyze(reference, ffmpeg=ffmpeg)
    tf = IA.analyze(target, ffmpeg=ffmpeg)
    g = _gain_map(rf, tf, max_db)
    low = round((g.get("sub_0_120", 0) + g.get("low_120_500", 0)) / 2, 2)
    mid = g.get("mid_500_2k", 0)
    hi_keys = [k for k in g if k.startswith("high") or k.startswith("air")]
    high = round(sum(g[k] for k in hi_keys) / max(1, len(hi_keys)), 2)
    af = ("equalizer=f=250:t=q:w=1:g=%.2f,"
          "equalizer=f=1200:t=q:w=1:g=%.2f,"
          "equalizer=f=5000:t=q:w=1:g=%.2f" % (low, mid, high))
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        subprocess.run([ffmpeg, "-y", "-v", "error", "-i", target, "-af", af,
                        "-c:a", "pcm_s16le", tmp], check=True)
        dest = out
        if loudness and rf.get("lufs") is not None:
            AP.normalize(ffmpeg, tmp, dest, lufs=rf["lufs"], tp=-1.5)
        else:
            import shutil
            shutil.copyfile(tmp, dest)
    except Exception as e:
        return {"ok": False, "error": "FFMPEG_FAILED", "detail": str(e), "eq": af}
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    after = IA.analyze(out, ffmpeg=ffmpeg)
    return {"ok": True, "reference": os.path.abspath(reference),
            "target": os.path.abspath(target), "output": os.path.abspath(out),
            "band_gain_db": g, "eq_filter": af,
            "before": {"lufs": tf.get("lufs"), "bands": tf.get("bands")},
            "after": {"lufs": after.get("lufs"), "bands": after.get("bands")},
            "reference_lufs": rf.get("lufs"),
            "note": "coarse 3-band envelope + loudness match; not a learned EQ inverse, "
                    "audition before delivery"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("reference")
    ap.add_argument("target")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--max-db", type=float, default=6.0)
    ap.add_argument("--no-loudness", action="store_true")
    a = ap.parse_args(argv)
    print(json.dumps(match(a.reference, a.target, a.out, a.ffmpeg, a.max_db,
                           not a.no_loudness), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
