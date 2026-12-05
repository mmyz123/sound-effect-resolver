#!/usr/bin/env python3
"""Acquire real/placeholder audio files into library/sounds/ for end-to-end use.

The bundled `library/index.json` references `sounds/<id>.wav` files that are NOT
shipped (binary assets). This helper fills those paths so `resolve.py` returns
playable files instead of a template path.

Modes (mutually exclusive; default = synthetic placeholders):
  (default)   Generate distinct procedural placeholders with the stdlib only.
              Each entry gets a scene-appropriate timbre (click / noise-burst /
              bell / ambient / animal-sweep / buzzer) so the clips are audibly
              different and roughly match their intent. Offline, zero extra deps,
              guaranteed to run. Good for pipeline tests.
  --manifest  Download from a JSON manifest of trusted CC0 URLs you curate:
                {"assets":[{"file":"ui_click_confirm.wav","url":"https://..."}]}
              (uses `requests`; the `file` field overrides the index basename)
  --ingest DIR  Copy local audio files from DIR, matched by basename to index entries.
  --check       Verify every index entry's `file` exists and is non-trivial; exit 1 if any miss.

Notes:
  - Synthetic placeholders are NOT real sound effects — replace them with curated
    CC0 clips (via --manifest / --ingest) before shipping anything.
  - Real CC0 sources to curate into a manifest: Kenney (kenney.nl, CC0), Mixkit,
    freesound.org (check per-clip license), jsfxr (procedural, CC0).

Usage:
  python scripts/download_samples.py                       # synthetic placeholders
  python scripts/download_samples.py --force               # re-synthesize existing
  python scripts/download_samples.py --check              # verify what's present
  python scripts/download_samples.py --manifest cc0.json  # real CC0 download
  python scripts/download_samples.py --ingest ./my_sfx    # copy a local SFX pack
"""

import argparse
import json
import math
import os
import random
import re
import struct
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from library import load_library  # noqa: E402

SR = 22050  # sample rate for synthetic placeholders


def _synth_target_path(library_path, entry):
    lib_dir = os.path.dirname(os.path.abspath(library_path))
    return os.path.normpath(os.path.join(lib_dir, entry["file"]))


def _to_frames(samples):
    """Convert a list of floats in [-1,1] to 16-bit PCM bytes."""
    b = bytearray()
    for s in samples:
        v = int(max(-1.0, min(1.0, s)) * 32767)
        b += struct.pack("<h", v)
    return bytes(b)


def _one_pole_lp(x, alpha):
    """Cheap deterministic low-pass; used for pink-ish noise and rumble."""
    out = []
    y = 0.0
    for v in x:
        y += alpha * (v - y)
        out.append(y)
    return out


def _one_pole_hp(x, alpha):
    """Cheap deterministic high-pass (x - lowpassed)."""
    lp = _one_pole_lp(x, alpha)
    return [v - l for v, l in zip(x, lp)]


def _pink_noise(rng, n):
    """Voss-McCartney-ish pink noise via cascaded one-pole mixing.

    White noise ("static hiss") was the main reason ambient placeholders
    sounded fake; pink noise has the -3dB/octave slope of rain/wind/fire.
    """
    white = [rng.uniform(-1, 1) for _ in range(n)]
    b0 = _one_pole_lp(white, 0.02)
    b1 = _one_pole_lp(white, 0.12)
    b2 = _one_pole_lp(white, 0.45)
    return [0.55 * w + 0.28 * a + 0.12 * b + 0.05 * c
            for w, a, b, c in zip(white, b0, b1, b2)]


def _adsr(n, sr, a_ms=10, d_ms=60, s_lvl=0.25, r_ms=80):
    """Simple attack-decay-sustain-release envelope."""
    a = max(1, int(sr * a_ms / 1000))
    d = max(1, int(sr * d_ms / 1000))
    r = max(1, int(sr * r_ms / 1000))
    hold = max(1, n - a - d - r)
    out = []
    for i in range(n):
        if i < a:
            out.append(i / a)
        elif i < a + d:
            out.append(1.0 - (1.0 - s_lvl) * (i - a) / d)
        elif i < a + d + hold:
            out.append(s_lvl)
        else:
            out.append(max(0.0, s_lvl * (1.0 - (i - a - d - hold) / r)))
    return out


def _scene_kind(entry):
    """Classify an entry into a timbre family from its tags/prompt/id.

    Uses whole-word matching against the union of sceneTags, keywords,
    prompt and id tokens (not loose substring scans), and a priority
    order so a specific family wins over a generic one (e.g. an
    `error buzz` entry is classified as buzz, not click, even though it
    also carries the `ui` tag).
    """
    corpus = set()
    corpus |= {t.lower() for t in entry.get("sceneTags", [])}
    corpus |= {k.lower() for k in entry.get("keywords", [])}
    corpus |= set(re.split(r"[^a-z0-9]+", (entry.get("prompt") or "").lower()))
    corpus |= set(re.split(r"[^a-z0-9]+", entry.get("id", "").lower()))
    corpus.discard("")

    # most specific families first
    families = [
        ("explosion", ["explosion", "boom", "impact", "crash", "blast", "bomb"]),
        ("buzz", ["error", "buzz", "alert", "warning", "fail", "glitch"]),
        ("animal", ["animal", "dog", "bird", "cat", "cow", "lion", "roar", "bark", "growl"]),
        ("ambient", ["ambient", "rain", "nature", "wind", "loop", "water", "fire", "forest"]),
        ("bell", ["coin", "success", "chime", "notification", "ping", "win", "levelup", "pickup"]),
        ("click", ["click", "tap", "confirm", "ui", "button", "pop", "toggle", "hover", "tick"]),
        ("tone", []),
    ]
    for fam, keys in families:
        if any(k in corpus for k in keys):
            return fam
    return "tone"


def _synth_scene(path, entry, duration, sr=SR, loudness=1.0):
    """Write a procedural placeholder whose timbre matches the entry's scene.

    `sr` controls the sample rate (default 22050); `loudness` (0.0-1.0, default
    1.0) scales the samples before 16-bit quantization. Both are best-effort:
    values are clamped on write so the file is always valid.
    """
    kind = _scene_kind(entry)
    # deterministic per-id RNG so re-runs are reproducible (and --check stays stable)
    seed = sum(ord(c) for c in entry.get("id", entry.get("file", "")))
    rng = random.Random(seed)

    dur = max(0.15, min(4.0, float(duration or 1.0)))
    n = int(sr * dur)

    if kind == "explosion":
        # filtered noise burst + low rumble + a short bright crack.
        noise = _pink_noise(rng, n)
        rumble = [math.sin(2 * math.pi * 48 * i / sr) for i in range(n)]
        crack = [math.sin(2 * math.pi * 1800 * i / sr) * math.exp(-i / (sr * 0.012))
                 for i in range(n)]
        out = []
        for i in range(n):
            env = math.exp(-i / max(1, sr * 0.22))
            out.append(0.62 * env * noise[i] + 0.35 * env * rumble[i] + 0.18 * crack[i])

    elif kind == "click":
        # two short transients with a tonal core instead of raw white clicks.
        out = [0.0] * n
        for center, amp, freq in [(int(sr * 0.008), 1.0, 2400.0),
                                  (int(sr * 0.042), 0.45, 1200.0)]:
            span = int(sr * 0.014)
            for j in range(span):
                idx = center + j
                if 0 <= idx < n:
                    env = math.sin(math.pi * j / span) ** 2
                    tone = math.sin(2 * math.pi * freq * j / sr)
                    out[idx] += amp * env * (0.65 * tone + 0.35 * rng.uniform(-1, 1))

    elif kind == "bell":
        # inharmonic partials + a soft strike transient (more metallic than a
        # pure harmonic stack); different seed per id keeps coins/chimes apart.
        base = 720.0 + (seed % 5) * 90.0
        partials = [(base, 1.0), (base * 2.76, 0.55), (base * 5.4, 0.28),
                    (base * 8.93, 0.12)]
        decay = max(1, int(sr * 0.32))
        strike = max(1, int(sr * 0.006))
        out = []
        for i in range(n):
            env = math.exp(-i / decay)
            s = sum(lvl * math.sin(2 * math.pi * f * i / sr) for f, lvl in partials)
            s /= sum(lvl for _, lvl in partials)
            if i < strike:
                s += 0.35 * rng.uniform(-1, 1)
            out.append(0.85 * env * s)

    elif kind == "ambient":
        # pink noise (rain/wind/fire bed) with a slow dynamic swell and a
        # gentle low-pass — replaces constant white-noise hiss.
        pink = _pink_noise(rng, n)
        smooth = _one_pole_lp(pink, 0.18)
        out = []
        for i in range(n):
            t = i / sr
            swell = 0.72 + 0.28 * math.sin(2 * math.pi * 0.23 * t)
            out.append(0.62 * (0.7 * smooth[i] + 0.3 * pink[i]) * swell)

    elif kind == "animal":
        # formant-like two-tone chirp with vibrato + a breathy noise layer;
        # a bare sine sweep was too synthetic for bark/meow placeholders.
        f0, f1 = (280.0, 640.0) if "dog" in entry.get("id", "") else (420.0, 720.0)
        env = _adsr(n, sr, 12, 90, 0.35, 140)
        out = []
        for i in range(n):
            t = i / sr
            p = i / max(1, n)
            f = f0 + (f1 - f0) * math.sin(math.pi * p)
            vib = 1 + 0.045 * math.sin(2 * math.pi * 14 * t)
            tone = math.sin(2 * math.pi * f * vib * t)
            formant = 0.5 * math.sin(2 * math.pi * f * 2.1 * vib * t)
            out.append(0.46 * env[i] * (tone + formant)
                       * (0.85 + 0.15 * rng.uniform(-1, 1)))

    elif kind == "buzz":
        # richer error buzz: fundamental + detuned partial + amplitude wobble,
        # decaying so it stays short and annoyed rather than a constant drone.
        out = []
        for i in range(n):
            t = i / sr
            vib = 1 + 0.08 * math.sin(2 * math.pi * 17 * t)
            a = math.sin(2 * math.pi * 215 * vib * t)
            b = math.sin(2 * math.pi * 432 * vib * t)
            sq = 1.0 if a > 0 else -1.0
            env = math.exp(-i / (sr * 0.22))
            out.append(0.42 * (0.55 * sq + 0.45 * b) * env)

    else:  # tone (legacy default)
        freq = 220.0 + (seed % 7) * 95.0
        attack = int(sr * 0.02)
        release = int(sr * 0.15)
        out = []
        for i in range(n):
            if i < attack:
                env = i / attack
            elif i > n - release:
                env = max(0.0, (n - i) / release)
            else:
                env = 1.0
            s = math.sin(2 * math.pi * freq * i / sr) \
                + 0.3 * math.sin(2 * math.pi * 2 * freq * i / sr)
            out.append(s * 0.6 * env)

    # ---- loudness + peak normalization ------------------------------------
    # Raw scene synthesis spans -8..-21 LUFS; shipping that means clicks blast
    # and ambience vanishes. Normalize RMS to a common floor, then cap peak.
    # Short clicks whose peak hits the ceiling stay at the ceiling (correct).
    out = [x * loudness for x in out]
    if out:
        dc = sum(out) / len(out)
        out = [x - dc for x in out]                       # remove DC offset
        rms = math.sqrt(sum(x * x for x in out) / len(out))
        target_rms = 0.14                                 # ~ -17 LUFS at 48k
        if rms > 1e-8:
            g = target_rms / rms
            out = [x * g for x in out]
        peak = max(abs(x) for x in out)
        ceiling = 0.89                                    # ~ -1 dBFS, no clipping
        if peak > ceiling:
            g = ceiling / peak
            out = [x * g for x in out]

    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(_to_frames(out))
    return path


def cmd_synthetic(library_path, force=False, sr=SR, loudness=1.0):
    lib = load_library(library_path)
    ok, skip = 0, 0
    for e in lib.get("sounds", []):
        target = _synth_target_path(library_path, e)
        if not force and os.path.exists(target) and os.path.getsize(target) > 1024:
            skip += 1
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        _synth_scene(target, e, e.get("duration", 1.0), sr=sr, loudness=loudness)
        ok += 1
    print(json.dumps({"mode": "synthetic", "written": ok, "skipped_existing": skip,
                      "sr": sr, "loudness": loudness}))


def cmd_manifest(library_path, manifest_path):
    with open(manifest_path, "r", encoding="utf-8") as f:
        man = json.load(f)
    assets = man.get("assets", [])
    try:
        import requests
    except Exception as e:
        print(json.dumps({"error": "requests not installed: " + str(e)}), file=sys.stderr)
        sys.exit(1)
    lib = load_library(library_path)
    by_base = {os.path.basename(e["file"]): e for e in lib.get("sounds", [])}
    ok, fail = 0, 0
    for a in assets:
        url = a.get("url")
        if not url:
            fail += 1
            continue
        tgt_name = a.get("file") or os.path.basename(url.split("?")[0])
        entry = by_base.get(tgt_name)
        if entry is None:
            lib_dir = os.path.dirname(os.path.abspath(library_path))
            target = os.path.normpath(os.path.join(lib_dir, "sounds", tgt_name))
        else:
            target = _synth_target_path(library_path, entry)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        try:
            with requests.get(url, stream=True, timeout=30) as r:
                r.raise_for_status()
                with open(target, "wb") as out:
                    for chunk in r.iter_content(chunk_size=8192):
                        out.write(chunk)
            ok += 1
        except Exception as e:
            fail += 1
            print(json.dumps({"download_failed": tgt_name, "error": str(e)}), file=sys.stderr)
    print(json.dumps({"mode": "manifest", "written": ok, "failed": fail}))


def cmd_ingest(library_path, src_dir):
    lib = load_library(library_path)
    ok, miss = 0, 0
    for e in lib.get("sounds", []):
        base = os.path.basename(e["file"])
        src = os.path.join(src_dir, base)
        if not os.path.exists(src):
            miss += 1
            continue
        target = _synth_target_path(library_path, e)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        import shutil
        shutil.copy(src, target)
        ok += 1
    print(json.dumps({"mode": "ingest", "copied": ok, "not_found_in_src": miss}))


def cmd_check(library_path):
    lib = load_library(library_path)
    missing = []
    present = 0
    for e in lib.get("sounds", []):
        lib_dir = os.path.dirname(os.path.abspath(library_path))
        target = os.path.normpath(os.path.join(lib_dir, e["file"]))
        if os.path.exists(target) and os.path.getsize(target) > 1024:
            present += 1
        else:
            missing.append(e.get("id", e.get("file")))
    print(json.dumps({"present": present, "missing": missing, "total": len(lib.get("sounds", []))}))
    if missing:
        sys.exit(1)


def main():
    ap = argparse.ArgumentParser(description="Acquire audio files into library/sounds/.")
    ap.add_argument("--library", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "library", "index.json"))
    ap.add_argument("--synthetic-only", action="store_true",
                    help="Force procedural placeholders even if other modes are added later")
    ap.add_argument("--force", action="store_true",
                    help="Re-synthesize entries that already have a file")
    ap.add_argument("--sr", type=int, default=SR,
                    help="Sample rate for synthetic placeholders (default 22050)")
    ap.add_argument("--loudness", type=float, default=1.0,
                    help="Per-sample scale for synthetic placeholders, 0.0-1.0 (default 1.0)")
    ap.add_argument("--manifest", default=None, help="JSON manifest of CC0 URLs to download")
    ap.add_argument("--ingest", default=None, help="Local dir of audio files to copy in")
    ap.add_argument("--check", action="store_true", help="Verify files exist; exit 1 if any miss")
    args = ap.parse_args()

    if args.check:
        cmd_check(args.library)
    elif args.manifest and not args.synthetic_only:
        cmd_manifest(args.library, args.manifest)
    elif args.ingest and not args.synthetic_only:
        cmd_ingest(args.library, args.ingest)
    else:
        cmd_synthetic(args.library, force=args.force, sr=args.sr, loudness=args.loudness)


if __name__ == "__main__":
    main()
