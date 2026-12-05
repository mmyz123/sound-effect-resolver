#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compose several sounds on one timeline into a single delivery clip.

Useful for notification sequences, intro stingers and accessibility cues that
are made of several short sounds rather than one recording. Sources can be a
WAV file, a procedural-bank id/query, a library hit, or a free-form requirement
resolved through the normal pipeline.

Design JSON:
  {
    "name": "timer_done",
    "sr": 48000,
    "bits": 24,
    "duration_ms": 2400,
    "cues": [
      {"source": "bank",    "value": "ui_click_confirm", "at_ms": 0,
       "gain_db": -3, "fade_out_ms": 12},
      {"source": "file",    "value": "./ding.wav",       "at_ms": 180},
      {"source": "library", "value": "ui timer done",    "at_ms": 500,
       "repeat": 2, "gap_ms": 250}
    ]
  }

Cue options: at_ms, gain_db, fade_in_ms, fade_out_ms, repeat, gap_ms.
If duration_ms is omitted it is derived from the last cue plus a 50 ms tail.
Rendering is deterministic; no randomness and no re-synthesis of input clips.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import resolve as R  # noqa: E402
import library as L  # noqa: E402
import procedural_bank as PB  # noqa: E402


def _decode_wav(path):
    with wave.open(path, "rb") as w:
        n = w.getnframes()
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(n)
    if sw == 2:
        a = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        v = np.where(v & 0x800000, v - 0x1000000, v)
        a = v.astype(np.float64) / 8388608.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    elif sw == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    else:
        raise ValueError("unsupported WAV sample width: %d" % sw)
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


def load_audio(path, sr, ffmpeg="ffmpeg"):
    """Return mono float samples resampled to `sr`."""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    if path.lower().endswith(".wav"):
        sig, src_sr = _decode_wav(path)
    else:
        proc = subprocess.run(
            [ffmpeg, "-v", "error", "-i", path, "-ac", "1", "-ar", str(sr),
             "-f", "f32le", "-"], capture_output=True)
        if proc.returncode != 0:
            raise RuntimeError("ffmpeg decode failed for %s: %s" %
                               (path, proc.stderr.decode("utf-8", "replace")[-300:]))
        sig = np.frombuffer(proc.stdout, dtype="<f4").astype(np.float64)
        src_sr = sr
    if src_sr != sr and len(sig) > 1:
        idx = np.arange(int(len(sig) * sr / float(src_sr)))
        sig = np.interp(idx * src_sr / float(sr), np.arange(len(sig)), sig)
    return sig


def resolve_cue(cue, library, scratch):
    """Resolve a cue's `value` to an audio file path."""
    kind = (cue.get("source") or "file").lower()
    value = cue.get("value") or ""
    if not value:
        raise ValueError("cue needs a non-empty value")
    if kind == "file":
        return value
    if kind == "bank":
        hit, _score = PB.best_match(value, commercial=cue.get("commercial", False),
                                    threshold=0.0)
        if hit is None:
            raise ValueError("no bank design matches %r" % value)
        path = os.path.join(scratch, hit["id"] + ".wav")
        if not os.path.exists(path):
            PB.render_wav(hit, path)
        return path
    if kind == "library":
        lib = L.load_library(library)
        hit, _score, _ranked = L.match_library(lib, value, threshold=0.0)
        if hit is None:
            raise ValueError("no library entry matches %r" % value)
        return os.path.join(os.path.dirname(os.path.abspath(library)), hit["file"])
    if kind == "query":
        res = R.resolve(value, library, bool(cue.get("commercial", False)),
                        float(cue.get("duration", 3.0)), None, "auto", True,
                        use_bank=True, realistic=False)
        return res["path"]
    raise ValueError("unknown cue source: %s" % kind)


def _fade(sig, sr, fade_in_ms, fade_out_ms):
    n = len(sig)
    if n == 0:
        return sig
    if fade_in_ms > 0:
        k = min(n, max(1, int(sr * fade_in_ms / 1000.0)))
        sig[:k] *= np.linspace(0.0, 1.0, k, endpoint=False)
    if fade_out_ms > 0:
        k = min(n, max(1, int(sr * fade_out_ms / 1000.0)))
        sig[-k:] *= np.linspace(1.0, 0.0, k, endpoint=False)
    return sig


def compose(design, out_path, library, ffmpeg="ffmpeg"):
    sr = int(design.get("sr", 48000))
    bits = int(design.get("bits", 24))
    if bits not in (16, 24):
        raise ValueError("bits must be 16 or 24")
    cues = design.get("cues") or []
    if not cues:
        raise ValueError("design has no cues")

    scratch = os.path.join(tempfile.gettempdir(), "ser_compose_cache")
    os.makedirs(scratch, exist_ok=True)
    loaded = []
    for cue in cues:
        path = resolve_cue(cue, library, scratch)
        sig = load_audio(path, sr, ffmpeg)
        gain = float(cue.get("gain_db", 0.0))
        sig = sig * (10.0 ** (gain / 20.0))
        sig = _fade(sig, sr, float(cue.get("fade_in_ms", 0)),
                    float(cue.get("fade_out_ms", 0)))
        repeat = max(1, int(cue.get("repeat", 1)))
        gap = max(0, int(round(sr * float(cue.get("gap_ms", 0)) / 1000.0)))
        if repeat > 1 and gap:
            block = np.concatenate([sig, np.zeros(gap)])
            sig = np.concatenate([block] * (repeat - 1) + [sig])
        elif repeat > 1:
            sig = np.concatenate([sig] * repeat)
        start = int(round(sr * float(cue.get("at_ms", 0)) / 1000.0))
        loaded.append((start, sig, cue))

    end = max(start + len(sig) for start, sig, _ in loaded)
    if design.get("duration_ms"):
        end = max(end, int(round(sr * float(design["duration_ms"]) / 1000.0)))
    else:
        end += int(round(sr * 0.05))  # 50 ms tail
    mix = np.zeros(end)
    clipped = []
    for start, sig, cue in loaded:
        if start >= end:
            clipped.append(cue.get("value"))
            continue
        n = min(len(sig), end - start)
        mix[start:start + n] += sig[:n]

    peak = float(np.max(np.abs(mix))) if len(mix) else 0.0
    if peak > 0.999:
        mix *= 0.999 / peak  # no hard clipping in a delivery master
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        if bits == 24:
            ints = np.clip(mix, -1, 1) * 8388607.0
            frames = b"".join(int(v & 0xFFFFFF).to_bytes(3, "little")
                              for v in ints.astype(np.int32).tolist())
        else:
            frames = (np.clip(mix, -1, 1) * 32767.0).astype("<i2").tobytes()
        with wave.open(out_path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(bits // 8)
            w.setframerate(sr)
            w.writeframes(frames)

    return {"out": os.path.abspath(out_path) if out_path else None,
            "cues": len(loaded), "duration_ms": round(len(mix) * 1000.0 / sr, 1),
            "sample_rate": sr, "bits": bits, "peak_dbfs": round(
                20 * np.log10(max(peak, 1e-12)), 2),
            "clipped_cues": clipped}


def parse_timecode_file(path, source="query", gap_ms=0, gain_db=0,
                        fade_in_ms=0, fade_out_ms=0):
    """Turn SRT/VTT/CSV subtitles into a composition design.

    Each subtitle line becomes a cue at its start time; its text is the cue
    value. The end time sets the cue duration for source=query so generated
    sounds fit the subtitle window. Extension picks the parser.

    SRT:  HH:MM:SS,mmm --> HH:MM:SS,mmm
    VTT:  HH:MM:SS.mmm --> HH:MM:SS.mmm (WEBVTT header / NOTE / STYLE skipped)
    CSV:  columns start_ms,end_ms,text (or start,end,text with s/rt timestamps)
    """
    ext = os.path.splitext(path)[1].lower()
    with open(path, encoding="utf-8-sig") as f:
        raw = f.read()

    cues = []
    if ext in (".srt", ".vtt"):
        # Normalize VTT dots to commas so one regex handles both.
        text = raw.replace(",", ",")
        pattern = re.compile(
            r"(\d{1,2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{3})")
        lines = text.splitlines()
        i = 0
        while i < len(lines):
            m = pattern.search(lines[i])
            if not m:
                i += 1
                continue
            start = _tc_to_ms(m.group(1))
            end = _tc_to_ms(m.group(2))
            i += 1
            body = []
            while i < len(lines) and lines[i].strip():
                body.append(lines[i].strip())
                i += 1
            value = " ".join(body)
            if value:
                cues.append(_make_tc_cue(value, start, end, source, gap_ms,
                                         gain_db, fade_in_ms, fade_out_ms))
    elif ext == ".csv":
        import csv
        import io
        reader = csv.DictReader(io.StringIO(raw))
        for row in reader:
            value = (row.get("text") or row.get("value") or "").strip()
            if not value:
                continue
            start = _tc_to_ms(row.get("start_ms") or row.get("start") or "0")
            end_raw = row.get("end_ms") or row.get("end") or ""
            end = _tc_to_ms(end_raw) if end_raw else start + 1000
            cues.append(_make_tc_cue(value, start, end, source, gap_ms,
                                     gain_db, fade_in_ms, fade_out_ms))
    else:
        raise ValueError("unsupported timecode file: %s (use .srt/.vtt/.csv)" % ext)

    if not cues:
        raise ValueError("no subtitle cues found in %s" % path)
    return {"name": os.path.splitext(os.path.basename(path))[0],
            "cues": cues}


def _tc_to_ms(value):
    value = str(value).strip()
    if value.isdigit():
        return int(value)
    m = re.match(r"(?:(\d+):)?(\d{1,2}):(\d{2})[,.](\d{1,3})", value)
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mi = int(m.group(2))
    s = int(m.group(3))
    frac = m.group(4).ljust(3, "0")[:3]
    return ((h * 3600 + mi * 60 + s) * 1000) + int(frac)


def _make_tc_cue(value, start, end, source, gap_ms, gain_db, fade_in_ms, fade_out_ms):
    cue = {"source": source, "value": value, "at_ms": start}
    if gain_db:
        cue["gain_db"] = gain_db
    if fade_in_ms:
        cue["fade_in_ms"] = fade_in_ms
    if fade_out_ms:
        cue["fade_out_ms"] = fade_out_ms
    if source == "query" and end > start:
        cue["duration"] = max(0.1, (end - start) / 1000.0)
    return cue


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compose sounds on one timeline.")
    ap.add_argument("design", nargs="?", help="Composition JSON (or use --srt/--vtt/--csv)")
    ap.add_argument("--out", required=True, help="Output WAV path")
    ap.add_argument("--srt", help="SRT subtitle file -> timeline cues")
    ap.add_argument("--vtt", help="WebVTT subtitle file -> timeline cues")
    ap.add_argument("--csv", help="CSV with start_ms,end_ms,text -> timeline cues")
    ap.add_argument("--source", default="query",
                    help="cue source for timecode import: file|bank|library|query (default query)")
    ap.add_argument("--gap-ms", type=int, default=0)
    ap.add_argument("--gain-db", type=float, default=0)
    ap.add_argument("--fade-out-ms", type=int, default=0)
    ap.add_argument("--library", default=R.DEFAULT_LIBRARY)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--lufs", type=float, default=None,
                    help="Optional EBU R128 normalize after mixing (needs ffmpeg)")
    args = ap.parse_args(argv)
    try:
        tc = args.srt or args.vtt or args.csv
        if tc:
            design = parse_timecode_file(tc, args.source, args.gap_ms,
                                         args.gain_db, 0, args.fade_out_ms)
        elif args.design:
            with open(args.design, encoding="utf-8") as f:
                design = json.load(f)
        else:
            raise ValueError("give a design JSON or one of --srt/--vtt/--csv")
        result = compose(design, args.out, args.library, args.ffmpeg)
        result["timecode_source"] = tc or None
        if args.lufs is not None:
            import audio_post as AP
            tmp = args.out + ".norm.wav"
            AP.normalize(args.ffmpeg, args.out, tmp, args.lufs)
            os.replace(tmp, args.out)
            result["normalized_lufs"] = args.lufs
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
