#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Give an agent "ears": measure and compare sound effects without ML models.

It decodes audio with ffmpeg to mono float PCM and computes acoustic features
in pure Python: peak / RMS / crest / DC / zero-crossing rate, envelope attack
and decay, an FFT spectrum with band energies / centroid / flatness, plus
EBU R128 loudness via audio_post (K-weighted RMS fallback for short clips).

Subcommands:
  describe FILE                    -> features + words + quality verdict
  compare  A B                     -> what differs, similarity 0..1
  rank     REF CAND...             -> candidates sorted by closeness to REF
  check    FILE [--lufs -18 ...]   -> PASS/FAIL against delivery constraints

No torch / CLAP / network. ffmpeg must be on PATH (or pass --ffmpeg).
"""

import argparse
import cmath
import json
import math
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

ANALYSIS_SR = 22050
FFT_SIZE = 8192


# ---------------------------------------------------------------------------
# Signal decode
# ---------------------------------------------------------------------------

def decode(ffmpeg, path, sr=ANALYSIS_SR):
    """Return (samples, sample_rate) decoded to mono float32 via ffmpeg.

    ffmpeg's default stereo->mono matrix uses 0.707 coefficients (power
    preserving). Correlated pan layers then sum above 1.0 and a perfectly
    legal file gets flagged CLIPPING. Analysis wants amplitude-preserving
    averaging (0.5/0.5); fall back to the default matrix for mono sources.
    """
    def _run(extra):
        cmd = [ffmpeg, "-v", "error", "-i", path]
        if extra:
            cmd += ["-af", extra]
        cmd += ["-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
        return subprocess.run(cmd, capture_output=True)

    proc = _run("pan=mono|c0=0.5*c0+0.5*c1")
    if proc.returncode != 0:
        proc = _run(None)
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg decode failed for %s: %s" %
                           (path, proc.stderr.decode("utf-8", "replace")[-400:]))
    raw = proc.stdout
    n = len(raw) // 4
    if n == 0:
        raise RuntimeError("no audio decoded from %s" % path)
    return list(struct.unpack("<%df" % n, raw[:n * 4])), sr


# ---------------------------------------------------------------------------
# DSP primitives (stdlib only)
# ---------------------------------------------------------------------------

def _fft(a):
    """Iterative radix-2 FFT. `a` length must be a power of two."""
    n = len(a)
    if n == 0 or (n & (n - 1)):
        raise ValueError("FFT size must be a power of two")
    out = list(a)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            out[i], out[j] = out[j], out[i]
    length = 2
    while length <= n:
        ang = -2 * math.pi / length
        wlen = cmath.exp(1j * ang)
        for i in range(0, n, length):
            w = 1.0 + 0j
            for k in range(length // 2):
                u = out[i + k]
                v = out[i + k + length // 2] * w
                out[i + k] = u + v
                out[i + k + length // 2] = u - v
                w *= wlen
        length <<= 1
    return out


def _db(x):
    return 20 * math.log10(max(x, 1e-12))


def analyze(path, ffmpeg="ffmpeg"):
    """Return a feature dict describing one audio file."""
    sig, sr = decode(ffmpeg, path)
    n = len(sig)
    dur = n / float(sr)

    peak = max(abs(x) for x in sig)
    mean = sum(sig) / n
    dc = abs(mean)
    rms = math.sqrt(sum(x * x for x in sig) / n)
    rms_db = _db(rms)
    crest = _db(peak) - rms_db if rms > 1e-9 else 0.0
    zcr = sum(1 for i in range(1, n) if (sig[i - 1] < 0) != (sig[i] < 0)) / float(n)

    # --- envelope: 10ms frame RMS -> attack and decay ----------------------
    frame = max(1, int(sr * 0.01))
    env = []
    for i in range(0, n, frame):
        chunk = sig[i:i + frame]
        env.append(math.sqrt(sum(x * x for x in chunk) / len(chunk)))
    pk = max(env) if env else 0.0
    pk_idx = env.index(pk) if env else 0
    attack_ms = pk_idx * frame / sr * 1000.0
    decay_ms = 0.0
    for i in range(pk_idx, len(env)):
        if env[i] <= pk * 0.001:  # -60 dB
            decay_ms = (i - pk_idx) * frame / sr * 1000.0
            break
    if decay_ms == 0.0:
        decay_ms = (len(env) - 1 - pk_idx) * frame / sr * 1000.0

    # --- spectrum: Hann window over the loudest part -----------------------
    size = min(FFT_SIZE, 1 << (max(0, int(math.log2(max(2, n))))))
    size = max(256, size)
    start = max(0, min(n - size, pk_idx * frame - size // 2))
    seg = sig[start:start + size]
    if len(seg) < size:
        seg += [0.0] * (size - len(seg))
    windowed = [v * (0.5 - 0.5 * math.cos(2 * math.pi * i / (size - 1)))
                for i, v in enumerate(seg)]
    spec = [abs(v) for v in _fft(windowed[:size])[:size // 2]]
    total = sum(spec) or 1.0
    freqs = [i * sr / float(size) for i in range(len(spec))]
    centroid = sum(f * m for f, m in zip(freqs, spec)) / total
    # spectral flatness: near 1 = noise, near 0 = tonal
    logsum = sum(math.log(m + 1e-12) for m in spec) / len(spec)
    gm = math.exp(logsum)
    am = sum(spec) / len(spec)
    flatness = min(1.0, gm / max(am, 1e-12))

    bands = {"sub_0_120": 0.0, "low_120_500": 0.0, "mid_500_2k": 0.0,
             "high_2k_6k": 0.0, "air_6k_plus": 0.0}
    for f, m in zip(freqs, spec):
        if f < 120:
            k = "sub_0_120"
        elif f < 500:
            k = "low_120_500"
        elif f < 2000:
            k = "mid_500_2k"
        elif f < 6000:
            k = "high_2k_6k"
        else:
            k = "air_6k_plus"
        bands[k] += m
    bands = {k: round(v / total, 4) for k, v in bands.items()}

    # --- loudness (ffmpeg truth, with short-clip fallback) -----------------
    lufs = None
    tp = None
    try:
        import audio_post as AP
        m = AP.measure_loudness_full(ffmpeg, path)
        if m.get("input_i") is not None and math.isfinite(m["input_i"]):
            lufs = m["input_i"]
        tp = m.get("input_tp")
        if lufs is None:
            lufs = AP.measure_short_lufs(ffmpeg, path)
    except Exception:
        pass

    # --- words + verdict ----------------------------------------------------
    words = []
    if centroid < 900:
        words.append("dark")
    elif centroid > 3500:
        words.append("bright")
    else:
        words.append("neutral")
    words.append("noisy" if flatness > 0.35 else "tonal")
    if bands["sub_0_120"] > 0.35:
        words.append("boomy")
    if bands["air_6k_plus"] > 0.15:
        words.append("airy")
    if attack_ms < 12 and decay_ms < 250:
        words.append("percussive")
    elif dur > 0.4 and decay_ms > dur * 800:
        words.append("sustained")

    flags = []
    if peak >= 0.999:
        flags.append("CLIPPING")
    if dc > 0.005:
        flags.append("DC_OFFSET")
    if rms_db < -55:
        flags.append("NEAR_SILENCE")
    if dur * 1000 < 50:
        flags.append("TOO_SHORT")
    if lufs is not None and lufs > -6:
        flags.append("VERY_LOUD")

    return {
        "file": os.path.abspath(path),
        "duration_ms": round(dur * 1000, 1),
        "sample_rate": sr,
        "peak_dbfs": round(_db(peak), 2),
        "rms_dbfs": round(rms_db, 2),
        "crest_factor_db": round(crest, 2),
        "dc_offset": round(dc, 6),
        "zcr": round(zcr, 4),
        "attack_ms": round(attack_ms, 1),
        "decay_ms": round(decay_ms, 1),
        "spectral_centroid_hz": round(centroid, 1),
        "spectral_flatness": round(flatness, 4),
        "bands": bands,
        "lufs": round(lufs, 2) if lufs is not None and math.isfinite(lufs) else None,
        "true_peak_dbtp": round(tp, 2) if tp is not None and math.isfinite(tp) else None,
        "descriptors": words,
        "flags": flags,
        "verdict": "FAIL" if flags else "OK",
    }


def quality_score(f):
    """Score 0-10 from measured features. Pure function of analyze() output.

    Dimensions (weights sum to 10):
      technical  3.0  no clipping / DC / silence / too-short / very-loud flags
      loudness   2.0  integrated LUFS in the -24..-12 sweet spot (or RMS proxy)
      dynamics   2.0  crest factor showing headroom without being flat
      spectrum   2.0  centroid + flatness in a sane range for a designed SFX
      length     1.0  duration in the practical 50..4000ms window
    Returns {score, grade, breakdown, penalties}. Never raises on partial data.
    """
    def num(d, k, default=0.0):
        v = d.get(k)
        return float(v) if isinstance(v, (int, float)) else default

    penalties = {}
    # technical: start at 3, deduct per flag
    tech = 3.0
    for flag in f.get("flags", []):
        deduct = {"CLIPPING": 1.5, "DC_OFFSET": 1.0, "NEAR_SILENCE": 2.0,
                  "TOO_SHORT": 1.0, "VERY_LOUD": 1.0}.get(flag, 0.5)
        tech -= deduct
        penalties[flag] = deduct
    tech = max(0.0, tech)

    # loudness sweet spot -24..-12 LUFS (short clips: rms_dbfs proxy -30..-14)
    lvl = f.get("lufs")
    if lvl is None:
        lvl = num(f, "rms_dbfs", -30)
        lo, hi, tol = -30.0, -14.0, 10.0
    else:
        lo, hi, tol = -24.0, -12.0, 8.0
    if lo <= lvl <= hi:
        loud = 2.0
    elif lvl < lo - tol or lvl > hi + tol:
        loud = 0.0
    else:
        dist = (lo - lvl) if lvl < lo else (lvl - hi)
        loud = 2.0 * max(0.0, 1.0 - dist / tol)

    # dynamics: crest 6-24 dB is healthy; flat (<3) or spiky (>30) penalized
    crest = num(f, "crest_factor_db", 0)
    if 6 <= crest <= 24:
        dyn = 2.0
    elif crest < 3 or crest > 30:
        dyn = 0.3
    else:
        dyn = 2.0 * (1.0 - min(1.0, abs(crest - 15) / 15.0) * 0.5)

    # spectrum: designed SFX usually 400-6000 Hz centroid, not pure noise
    cen = num(f, "spectral_centroid_hz", 0)
    flat = num(f, "spectral_flatness", 0)
    spec = 1.0 * (1.0 if 300 <= cen <= 7000 else max(0.0, 1.0 - abs(cen - 2000) / 8000.0))
    spec += 1.0 * (1.0 if flat <= 0.6 else max(0.0, 1.0 - (flat - 0.6) / 0.4))

    # length: 50-4000 ms practical
    dur = num(f, "duration_ms", 0)
    if 50 <= dur <= 4000:
        length = 1.0
    elif dur < 50:
        length = max(0.0, dur / 50.0)
    else:
        length = max(0.0, 1.0 - (dur - 4000) / 16000.0)

    breakdown = {
        "technical": round(tech, 2), "loudness": round(loud, 2),
        "dynamics": round(dyn, 2), "spectrum": round(spec, 2),
        "length": round(length, 2),
    }
    score = round(tech + loud + dyn + spec + length, 1)
    score = max(0.0, min(10.0, score))
    grade = "A" if score >= 8.5 else "B" if score >= 7 else \
            "C" if score >= 5 else "D" if score >= 3 else "F"
    return {"score": score, "grade": grade, "breakdown": breakdown,
            "penalties": penalties}


def compare_features(a, b):
    """Compare two feature dicts. Similarity 1 = acoustically identical."""
    def num(d, k, default=0.0):
        v = d.get(k)
        return float(v) if isinstance(v, (int, float)) else default

    dl = num(a, "lufs", num(a, "rms_dbfs", -30)) - num(b, "lufs", num(b, "rms_dbfs", -30))
    dcen = num(a, "spectral_centroid_hz") - num(b, "spectral_centroid_hz")
    dflat = num(a, "spectral_flatness") - num(b, "spectral_flatness")
    ddur = num(a, "duration_ms") - num(b, "duration_ms")
    ba = a.get("bands", {})
    bb = b.get("bands", {})
    band_dist = sum(abs(ba.get(k, 0) - bb.get(k, 0))
                    for k in ("sub_0_120", "low_120_500", "mid_500_2k",
                              "high_2k_6k", "air_6k_plus"))

    # weighted distance -> similarity; loudness 1dB, centroid 1kHz, flatness 0.2
    dist = (min(1.0, abs(dl) / 6.0) * 0.3
            + min(1.0, abs(dcen) / 2500.0) * 0.3
            + min(1.0, abs(dflat) / 0.5) * 0.15
            + min(1.0, abs(ddur) / 1000.0) * 0.1
            + min(1.0, band_dist / 1.5) * 0.15)
    similarity = round(max(0.0, 1.0 - dist), 3)

    diff = {
        "loudness_db": round(dl, 2),
        "centroid_hz": round(dcen, 1),
        "flatness": round(dflat, 4),
        "duration_ms": round(ddur, 1),
        "band_distance": round(band_dist, 4),
    }
    notes = []
    if abs(dl) >= 1:
        notes.append("A is %.1f dB %s than B" % (abs(dl), "louder" if dl > 0 else "quieter"))
    if abs(dcen) >= 400:
        notes.append("A is %s" % ("brighter" if dcen > 0 else "darker"))
    if abs(dflat) >= 0.08:
        notes.append("A is more %s" % ("noisy" if dflat > 0 else "tonal"))
    if abs(ddur) >= 100:
        notes.append("A is %s" % ("longer" if ddur > 0 else "shorter"))
    if not notes:
        notes.append("acoustically very close")
    return {"similarity": similarity, "difference": diff, "notes": notes}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_describe(args):
    f = analyze(args.file, args.ffmpeg)
    f["quality"] = quality_score(f)
    print(json.dumps(f, ensure_ascii=False, indent=2))
    return 0


def cmd_compare(args):
    a = analyze(args.a, args.ffmpeg)
    b = analyze(args.b, args.ffmpeg)
    res = compare_features(a, b)
    res["a"] = {"file": a["file"], "descriptors": a["descriptors"],
                "lufs": a["lufs"], "centroid": a["spectral_centroid_hz"]}
    res["b"] = {"file": b["file"], "descriptors": b["descriptors"],
                "lufs": b["lufs"], "centroid": b["spectral_centroid_hz"]}
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def cmd_rank(args):
    ref = analyze(args.reference, args.ffmpeg)
    results = []
    for p in args.candidates:
        try:
            f = analyze(p, args.ffmpeg)
            # A = candidate, B = reference, so the wording reads naturally:
            # "A is brighter" means the candidate is brighter than the target.
            cmp = compare_features(f, ref)
            q = quality_score(f)
            # Similarity is primary; quality breaks near-ties and vetoes broken
            # audio. Blend: 70% similarity + 30% normalized quality.
            combined = round(0.7 * cmp["similarity"] + 0.3 * (q["score"] / 10.0), 4)
            results.append({"file": p, "similarity": cmp["similarity"],
                            "quality": q, "score": combined,
                            "notes": cmp["notes"], "flags": f["flags"],
                            "descriptors": f["descriptors"]})
        except Exception as e:
            results.append({"file": p, "error": str(e)})
    results.sort(key=lambda x: x.get("score", -1), reverse=True)
    print(json.dumps({"reference": args.reference, "ranked": results[:args.limit]},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_pick(args):
    """Select the best-sounding file regardless of a reference."""
    results = []
    for p in args.candidates:
        try:
            f = analyze(p, args.ffmpeg)
            q = quality_score(f)
            results.append({"file": p, "quality": q, "flags": f["flags"],
                            "descriptors": f["descriptors"],
                            "lufs": f["lufs"], "centroid": f["spectral_centroid_hz"]})
        except Exception as e:
            results.append({"file": p, "error": str(e)})
    results.sort(key=lambda x: x.get("quality", {}).get("score", -1), reverse=True)
    print(json.dumps({"best": results[0] if results else None, "ranked": results},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_check(args):
    f = analyze(args.file, args.ffmpeg)
    levels = []
    lvl = f["lufs"] if f["lufs"] is not None else f["rms_dbfs"]
    if args.lufs is not None and abs(lvl - args.lufs) > args.tol:
        levels.append("loudness %.1f differs from target %.1f by > %.1f LUFS"
                      % (lvl, args.lufs, args.tol))
    if args.max_tp is not None and f["true_peak_dbtp"] is not None \
            and f["true_peak_dbtp"] > args.max_tp:
        levels.append("true peak %.1f above ceiling %.1f"
                      % (f["true_peak_dbtp"], args.max_tp))
    if args.min_ms is not None and f["duration_ms"] < args.min_ms:
        levels.append("duration %.0fms below minimum %.0fms"
                      % (f["duration_ms"], args.min_ms))
    problems = f["flags"] + levels
    print(json.dumps({"file": f["file"], "result": "FAIL" if problems else "PASS",
                      "quality": quality_score(f), "features": f,
                      "problems": problems}, ensure_ascii=False, indent=2))
    return 1 if problems else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Listen to / verify audio with measured features.")
    ap.add_argument("--ffmpeg", default="ffmpeg", help="ffmpeg binary (default: PATH)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("describe", help="Measure one file")
    d.add_argument("file")
    d.set_defaults(func=cmd_describe)

    c = sub.add_parser("compare", help="Compare two files (A relative to B)")
    c.add_argument("a")
    c.add_argument("b")
    c.set_defaults(func=cmd_compare)

    r = sub.add_parser("rank", help="Rank candidates by closeness + quality")
    r.add_argument("reference")
    r.add_argument("candidates", nargs="+")
    r.add_argument("--limit", type=int, default=10)
    r.set_defaults(func=cmd_rank)

    p = sub.add_parser("pick", help="Pick the best-sounding candidate by quality score")
    p.add_argument("candidates", nargs="+")
    p.set_defaults(func=cmd_pick)

    k = sub.add_parser("check", help="Delivery gate: loudness/peak/duration")
    k.add_argument("file")
    k.add_argument("--lufs", type=float, default=None)
    k.add_argument("--tol", type=float, default=1.5)
    k.add_argument("--max-tp", type=float, default=None)
    k.add_argument("--min-ms", type=float, default=None)
    k.set_defaults(func=cmd_check)

    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
