#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified entry: consume a SEDS JSON (or a plain spec table) and synthesize audio.

This is the front door for "a design document -> ready-to-ship SFX". It reads a
SEDS document (structure defined in references/seds.schema.json), dispatches each
entry to the right synthesis strategy, and writes a per-module output tree:

    <out>/master/      24-bit WAV masters (all entries)
    <out>/delivery/    >120ms -> OGG (libvorbis q5); <=120ms -> 16-bit WAV
    <out>/android_raw/ notification subset (only when the entry is an alert that
                       must fire outside the foreground)

Provider selection is automatic per entry:
  - `kind` in {glide, airflow, bell, struck}  -> synth_expansion (strict peak/DC/tail)
  - otherwise (timbre/pitch driven)           -> synth_multitimer (wood/glass partials)
Both engines share the same mono/48k + LUFS + true-peak contract.

Usage:
  python scripts/synth_seds.py designs/multi_timer_seds.json
  python scripts/synth_seds.py my_design.json --out ./out --no-android-raw
  python scripts/synth_seds.py my_design.json --out ./out --verify
  python scripts/synth_seds.py my_design.json --out ./out --incremental
  python scripts/synth_seds.py my_design.json --ffmpeg /path/to/ffmpeg

If a SEDS entry lacks the fields an engine needs, it is reported and skipped
rather than aborting the whole batch, so a partially-specified design still
produces every sound it can.
"""

import argparse
import hashlib
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

# ---------------------------------------------------------------------------
# Load the SEDS document. Accept either the canonical {"module","sfx":[...]}
# shape or a bare list of entries, so a hand-written table also works.
# ---------------------------------------------------------------------------
def load_seds(path):
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    if isinstance(doc, list):
        return {"module": {"name": "custom", "platform": "other", "defaults": {}}, "sfx": doc}
    if "sfx" not in doc:
        raise ValueError("SEDS must contain a top-level 'sfx' array")
    return doc


def entry_engine(entry):
    """Pick the synthesis engine for one entry."""
    kind = (entry.get("kind") or "").lower()
    if kind in ("glide", "airflow", "bell", "struck"):
        return "expansion"
    return "multitimer"


def ensure_dirs(out_root, with_android):
    paths = {
        "master": os.path.join(out_root, "master"),
        "delivery": os.path.join(out_root, "delivery"),
    }
    for p in paths.values():
        os.makedirs(p, exist_ok=True)
    if with_android:
        # Created lazily in the loop only when a notification entry actually exists.
        paths["android_raw"] = os.path.join(out_root, "android_raw")
    return paths


def write_wav(path, sig, sr, bits):
    """24/16-bit PCM mono WAV writer (shared by both engines' outputs)."""
    import wave
    n = len(sig)
    if bits == 24:
        ints = np.clip(sig, -1.0, 1.0)
        ints = (ints * 8388607.0).astype(np.int32)
        frames = b"".join(int(v & 0xFFFFFF).to_bytes(3, "little", signed=False)
                          for v in ints.tolist())
    else:
        ints = (np.clip(sig, -1.0, 1.0) * 32767.0).astype("<i2")
        frames = ints.tobytes()
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(bits // 8)
        w.setframerate(sr)
        w.writeframes(frames)
    return path


CACHE_VERSION = "synth_cache_v1"


def entry_fingerprint(entry, engine, opts):
    """Stable identity for one render: spec + engine + output-shape options."""
    payload = {
        "v": CACHE_VERSION,
        "engine": engine,
        "opts": {"ogg": bool(opts.get("ogg", True)),
                 "android": bool(opts.get("android", True))},
        "entry": entry,
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def load_cache(out_root):
    path = os.path.join(out_root, ".synth_cache.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(out_root, cache):
    path = os.path.join(out_root, ".synth_cache.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2, sort_keys=True)
    return path


def cache_outputs_exist(out_root, sid, container, android):
    master = os.path.join(out_root, "master", sid + ".wav")
    ext = ".ogg" if str(container).startswith("OGG") else ".wav"
    delivery = os.path.join(out_root, "delivery", sid + ext)
    if not (os.path.exists(master) and os.path.getsize(master) > 44):
        return False
    if not (os.path.exists(delivery) and os.path.getsize(delivery) > 44):
        return False
    if android and not os.path.exists(os.path.join(out_root, "android_raw", android)):
        return False
    return True


def export_ogg(ffmpeg, wav_path, ogg_path, quality=5):
    import subprocess
    subprocess.run([ffmpeg, "-y", "-i", wav_path, "-c:a", "libvorbis",
                    "-q:a", str(quality), ogg_path],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return ogg_path


def verify_with_ffmpeg(ffmpeg, out_root, rows, tol=1.5):
    """Measure each master WAV with ffmpeg (BS.1770 truth) and write verification.csv.

    The built-in estimator is now accurate to ~0.03 dB, but a real delivery
    should still be checked against the same tool the receiving platform uses.
    Returns (path, pass_count, fail_count).
    """
    import csv

    import audio_post as ap  # noqa: E402

    vpath = os.path.join(out_root, "verification.csv")
    good = bad = 0
    with open(vpath, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "target_lufs", "ffmpeg_lufs", "drift_db",
                    "ffmpeg_tp", "target_tp", "result"])
        for sid, engine, dur_ms, tgt, meas_l, tp, container, flag, entry in rows:
            wav = os.path.join(out_root, "master", sid + ".wav")
            tgt_lufs = float(tgt) if tgt is not None else None
            tgt_tp = entry.get("true_peak_db")
            try:
                m = ap.measure_loudness_full(ffmpeg, wav)
                ff_l = m["input_i"]
                ff_tp = m["input_tp"]
                # loudnorm's 400ms gate reports -inf for short UI ticks; use
                # K-weighted RMS so those are checked, not skipped.
                if ff_l is None or not math.isfinite(ff_l):
                    try:
                        ff_l = ap.measure_short_lufs(ffmpeg, wav)
                    except Exception:
                        pass
                drift = (ff_l - tgt_lufs) if (tgt_lufs is not None and
                                              ff_l is not None and math.isfinite(ff_l)) else None
                # near-silence (-inf) with no target is acceptable; a stated
                # LUFS target that cannot be measured is a failure.
                ok = (drift is not None and abs(drift) <= tol) or (
                    tgt_lufs is None and (ff_l is None or not math.isfinite(ff_l)))
                if ok:
                    good += 1
                else:
                    bad += 1
                w.writerow([sid, tgt_lufs,
                            "" if ff_l is None or not math.isfinite(ff_l) else round(ff_l, 2),
                            "" if drift is None else round(drift, 2),
                            "" if ff_tp is None or not math.isfinite(ff_tp) else round(ff_tp, 2),
                            tgt_tp, "PASS" if ok else "FAIL"])
            except Exception as e:  # noqa: BLE001 - one bad file must not abort report
                bad += 1
                w.writerow([sid, tgt_lufs, "", "", "", tgt_tp,
                            "FAIL(measure:%s)" % str(e).replace(",", " ")])
    return vpath, good, bad


NOTIFY_HINTS = ("complete", "reminder", "warning", "loop_round", "到点", "剩余",
                "完成", "走到 0", "跑完一轮", "跑完一轮并")


def is_notification_alert(entry):
    """Heuristic: entries that must fire OUTSIDE the app foreground belong in
    res/raw — i.e. timer-done / warning / reminder / loop-round alerts. UI-only
    ticks and in-app confirm prompts are excluded even if they are 'alert'."""
    eid = (entry.get("id") or "").lower()
    # Explicit UI / in-app cues never go to notification channels.
    if (entry.get("category") or "").lower() == "ui":
        return False
    if "confirm" in eid or "prompt" in (entry.get("intent") or "").lower():
        return False
    trig = " ".join([(entry.get("trigger") or ""), (entry.get("intent") or ""),
                     eid]).lower()
    return any(h in trig for h in NOTIFY_HINTS)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Synthesize all SFX in a SEDS JSON, dispatching per-entry to "
                    "the appropriate engine and producing master/delivery trees.")
    ap.add_argument("seds", help="Path to a SEDS JSON (or a bare list of entries)")
    ap.add_argument("--out", default=None,
                    help="Output root (default: <skill>/output/<module-or-file-stem>)")
    ap.add_argument("--ffmpeg", default="ffmpeg",
                    help="ffmpeg binary for OGG export (default: ffmpeg on PATH)")
    ap.add_argument("--no-android-raw", action="store_true",
                    help="Do not emit the android_raw/ notification subset")
    ap.add_argument("--no-ogg", action="store_true",
                    help="Keep delivery as WAV16 only (skip OGG export)")
    ap.add_argument("--manifest", action="store_true",
                    help="Also write manifest.csv (id,engine,duration,target/measured LUFS,"
                         "TP,container,flag,license,tier) next to the output tree")
    ap.add_argument("--verify", action="store_true",
                    help="After synthesis, measure every master WAV with ffmpeg loudnorm "
                         "and write verification.csv (target vs measured LUFS/TP, drift, "
                         "PASS/FAIL). Catches any drift between the built-in estimator "
                         "and real BS.1770; needs ffmpeg.")
    ap.add_argument("--incremental", action="store_true",
                    help="Skip entries whose spec and output shape are unchanged and whose "
                         "files still exist. Fingerprints live in .synth_cache.json.")
    ap.add_argument("--force", action="store_true",
                    help="Re-render every entry even when --incremental would reuse it.")
    args = ap.parse_args(argv)

    doc = load_seds(args.seds)
    sfx = doc.get("sfx", [])
    if not sfx:
        print(json.dumps({"error": "no sfx entries"}), file=sys.stderr)
        return 2

    module_name = ((doc.get("module") or {}).get("name") or "custom")
    stem = os.path.splitext(os.path.basename(args.seds))[0]
    out_root = args.out or os.path.join(
        os.path.dirname(HERE), "output", stem)

    want_android = not args.no_android_raw
    paths = ensure_dirs(out_root, want_android)

    # Import engines lazily so a missing numpy only fails here (with a clear msg).
    import synth_multitimer as mt
    import synth_expansion as exp

    rows = []
    skipped = []
    status = {}
    cache = load_cache(out_root) if args.incremental else {}
    render_opts = {"ogg": not args.no_ogg, "android": want_android}
    for entry in sfx:
        sid = entry.get("id", "sfx_unnamed")
        engine = entry_engine(entry)
        fp = entry_fingerprint(entry, engine, render_opts)
        notify = want_android and is_notification_alert(entry)
        android_src = android_dst = None
        if notify:
            ext = ".wav" if args.no_ogg else ".ogg"
            android_src = sid + ext
            android_dst = ("sfx_warning" if sid == "sfx_warning_30" else sid) + ext

        # Incremental reuse: spec unchanged + all expected files present.
        cached = cache.get(sid)
        if (args.incremental and not args.force and cached
                and cached.get("fingerprint") == fp
                and cache_outputs_exist(out_root, sid, cached.get("container"),
                                        cached.get("android_dst"))):
            if notify and cached.get("android_src"):
                src = os.path.join(paths["delivery"], cached["android_src"])
                dst = os.path.join(paths["android_raw"], cached["android_dst"])
                if os.path.exists(src) and not os.path.exists(dst):
                    import shutil
                    os.makedirs(paths["android_raw"], exist_ok=True)
                    shutil.copy(src, dst)
            rows.append((sid, engine, cached["dur_ms"], entry.get("loudness_lufs"),
                         cached["lufs"], cached["tp"], cached["container"],
                         cached["flag"], entry))
            status[sid] = "cached"
            continue

        try:
            if engine == "expansion":
                sig, ok = exp.build_one(entry, mt.SR)
                flag = "" if ok else "LUFS差"
                lufs = exp.metrics(sig, mt.SR)[0]
            else:
                sig = mt.synth_one(entry, mt.SR)
                lufs = mt.lufs_of(sig, mt.SR)
                flag = ""

            dur_ms = entry.get("duration_ms", len(sig) / mt.SR * 1000)
            tp = 20 * float(np.log10(np.max(np.abs(sig)) + 1e-12))

            wav16 = os.path.join(paths["master"], sid + ".wav")
            write_wav(wav16, sig, mt.SR, 24)

            if dur_ms > 120 and not args.no_ogg:
                wv = os.path.join(paths["delivery"], sid + ".wav")
                write_wav(wv, sig, mt.SR, 16)
                og = os.path.join(paths["delivery"], sid + ".ogg")
                try:
                    export_ogg(args.ffmpeg, wv, og)
                    os.remove(wv)
                    container = "OGG"
                except Exception as e:  # ffmpeg missing / failed
                    container = "WAV16(ogg失败:%s)" % e
                    android_src = android_dst = None
            else:
                write_wav(os.path.join(paths["delivery"], sid + ".wav"), sig, mt.SR, 16)
                container = "WAV16"

            if notify and android_src:
                src_dir = paths["delivery"]
                ext = ".ogg" if os.path.exists(os.path.join(src_dir, sid + ".ogg")) else ".wav"
                src = os.path.join(src_dir, sid + ext)
                if os.path.exists(src):
                    import shutil
                    os.makedirs(paths["android_raw"], exist_ok=True)
                    # Convention: the 30s warning ships as res/raw/sfx_warning.
                    dst_name = "sfx_warning" + ext if sid == "sfx_warning_30" else sid + ext
                    shutil.copy(src, os.path.join(paths["android_raw"], dst_name))
                    android_src, android_dst = sid + ext, dst_name

            row = (sid, engine, round(dur_ms), entry.get("loudness_lufs"),
                   round(lufs, 2), round(tp, 2), container, flag or "OK", entry)
            rows.append(row)
            status[sid] = "rendered"
            if args.incremental:
                cache[sid] = {"fingerprint": fp, "container": container,
                              "dur_ms": row[2], "lufs": row[4], "tp": row[5],
                              "flag": row[7], "android_src": android_src,
                              "android_dst": android_dst}
        except Exception as e:  # noqa: BLE001 - skip bad entry, keep the batch going
            skipped.append((sid, str(e)))
            cache.pop(sid, None)

    if args.incremental:
        cpath = save_cache(out_root, cache)
        print("cache -> %s (%d entries)" % (cpath, len(cache)))

    print(f"{'id':24} {'engine':11} {'state':>8} {'dur':>5} {'tgtL':>7} {'measL':>7} {'TP':>7} {'fmt':>10}  flag")
    print("-" * 102)
    for r in rows:
        print(f"{r[0]:24} {r[1]:11} {status.get(r[0], ''):>8} {r[2]:>5} {str(r[3]):>7} {r[4]:>7} {r[5]:>7} {r[6]:>10}  {r[7]}")
    if skipped:
        print("\nSKIPPED:")
        for sid, why in skipped:
            print(f"  {sid}: {why}")

    if args.manifest and rows:
        import csv
        mpath = os.path.join(out_root, "manifest.csv")
        with open(mpath, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "engine", "duration_ms", "target_lufs", "measured_lufs",
                        "true_peak_db", "container", "flag", "license", "tier",
                        "trigger", "intent", "category"])
            for r in rows:
                e = r[8]
                w.writerow([r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7],
                            e.get("license", ""), e.get("tier", ""),
                            (e.get("trigger") or "").replace("\n", " "),
                            e.get("intent", ""), e.get("category", "")])
        print(f"manifest -> {mpath}")

    if args.verify and rows:
        vpath, good, bad = verify_with_ffmpeg(args.ffmpeg, out_root, rows)
        print(f"verification -> {vpath}  ({good} PASS, {bad} FAIL, tol=1.5 LUFS)")

    print(f"\nmodule={module_name}  wrote {len(rows)} sounds -> {out_root}")
    return 0 if not skipped else 1


if __name__ == "__main__":
    sys.exit(main())
