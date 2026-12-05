#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Chaos testing for sound effects.

A contract says a sound is acceptable in ideal conditions. This tool asks the
opposite question: after the game engine, the CDN and the browser have chewed
on it, does it still pass? Each mutation is a realistic delivery degradation
(transcode, low-pass, bit-crush, gain drop, trim, resample, DC, noise). The
sweep re-runs an acceptance contract against every mutated copy and reports
the failure boundary.

  python scripts/fault_injection.py mutations
  python scripts/fault_injection.py apply sfx.wav bad.wav --mutation mp3_low
  python scripts/fault_injection.py sweep sfx.wav --contract contract.json --out ./faults

ffmpeg + numpy + stdlib only. Deterministic: same source + mutation = same sha.
"""

import argparse
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402
import inspect_audio as IA  # noqa: E402
import contract_test as CT  # noqa: E402


def _ffmpeg_args(o):
    """Build ffmpeg tail for codec mutations."""
    def pick(key, default):
        return o.get(key, default)

    def mp3():
        return ["-ac", "1", "-c:a", "libmp3lame", "-q:a", str(pick("q", 9))]

    def ogg():
        return ["-ac", "1", "-c:a", "libvorbis", "-q:a", str(pick("q", 0))]

    def aac():
        return ["-ac", "1", "-c:a", "aac", "-b:a", str(pick("bitrate", "32k"))]

    def lpf():
        return ["-af", "lowpass=f=%d" % int(pick("hz", 1000)),
                "-ar", str(pick("sr", 48000))]

    def gain():
        return ["-af", "volume=%ddB" % int(pick("db", -24)),
                "-ar", str(pick("sr", 48000))]

    def trim():
        return ["-af", "atrim=end=%.3f,asetpts=PTS-STARTPTS" %
                (float(pick("keep_ms", 120)) / 1000.0),
                "-ar", str(pick("sr", 48000))]

    def resample():
        return ["-ac", "1", "-ar", str(pick("sr", 8000))]

    return {"mp3": mp3, "ogg": ogg, "aac": aac, "lpf": lpf,
            "gain": gain, "trim": trim, "resample": resample}[o["op"]]()


# name -> description, engine, default options
MUTATIONS = {
    "mp3_low":    {"desc": "low-bitrate MP3 (CDN / mobile transfer)", "engine": "ffmpeg", "op": "mp3", "q": 9},
    "mp3_mid":    {"desc": "medium MP3 (streaming default)", "engine": "ffmpeg", "op": "mp3", "q": 5},
    "ogg_low":    {"desc": "low-quality Vorbis (web audio fallback)", "engine": "ffmpeg", "op": "ogg", "q": 0},
    "aac_low":    {"desc": "32 kbps AAC (mobile / browser capture)", "engine": "ffmpeg", "op": "aac", "bitrate": "32k"},
    "lpf_4k":     {"desc": "4 kHz low-pass (cheap speaker / voice channel)", "engine": "ffmpeg", "op": "lpf", "hz": 4000},
    "lpf_1k":     {"desc": "1 kHz low-pass (telephony bandwidth)", "engine": "ffmpeg", "op": "lpf", "hz": 1000},
    "gain_m12":   {"desc": "12 dB gain drop (bus mismatch)", "engine": "ffmpeg", "op": "gain", "db": -12},
    "gain_m24":   {"desc": "24 dB gain drop (mute-by-mistake)", "engine": "ffmpeg", "op": "gain", "db": -24},
    "trim_120ms": {"desc": "trim to 120 ms (premature note-off)", "engine": "ffmpeg", "op": "trim", "keep_ms": 120},
    "resample_8k": {"desc": "8 kHz resample (legacy voice pipeline)", "engine": "ffmpeg", "op": "resample", "sr": 8000},
    "bitcrush_6": {"desc": "6-bit quantisation (old hardware mixer)", "engine": "numpy", "bits": 6},
    "noise_20db": {"desc": "20 dB SNR broadband noise (noisy capture)", "engine": "numpy", "snr": 20.0},
    "dc_offset":  {"desc": "DC offset 0.03 (bad ADC / unbalanced line)", "engine": "numpy", "dc": 0.03},
}


def _write_wav(path, sig, sr):
    pcm = np.clip(sig * 32767.0, -32768, 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def apply(ffmpeg, src, dst, mutation, **opts):
    """Apply one degradation and return provenance for the mutated file."""
    spec = MUTATIONS.get(mutation)
    if not spec:
        return {"ok": False, "error": "unknown mutation %r" % mutation,
                "available": sorted(MUTATIONS)}
    if not os.path.isfile(src):
        return {"ok": False, "error": "source not found: %s" % src}
    cfg = dict(spec)
    cfg.update({k: v for k, v in opts.items() if k in spec})
    os.makedirs(os.path.dirname(os.path.abspath(dst)) or ".", exist_ok=True)
    if cfg["engine"] == "ffmpeg":
        cmd = [ffmpeg, "-y", "-v", "error", "-i", src] + _ffmpeg_args(cfg) + [dst]
        r = subprocess.run(cmd, capture_output=True)
        if r.returncode != 0 or not os.path.isfile(dst):
            return {"ok": False, "error": "ffmpeg failed",
                    "stderr": r.stderr.decode("utf-8", "replace")[-400:]}
    else:
        sig, sr = IA.decode(ffmpeg, src, 48000)
        x = np.asarray(sig, dtype=np.float64)
        if cfg.get("op") == "bitcrush" or "bits" in cfg:
            levels = 2 ** int(cfg.get("bits", 6)) - 1
            x = np.round(x * levels) / float(levels)
        elif cfg.get("op") == "noise" or "snr" in cfg:
            rng = np.random.default_rng(20261203)
            power = float(np.mean(x ** 2)) or 1e-12
            noise = rng.standard_normal(len(x)) * np.sqrt(power / (10 ** (float(cfg["snr"]) / 10.0)))
            x = x + noise
        elif "dc" in cfg:
            x = x + float(cfg["dc"])
        _write_wav(dst, x / max(1e-9, float(np.max(np.abs(x))) / 0.95), sr)
    raw = open(dst, "rb").read()
    return {"ok": True, "mutation": mutation, "description": cfg["desc"],
            "engine": cfg["engine"], "path": os.path.abspath(dst),
            "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _load_contract(contract):
    if isinstance(contract, dict):
        return contract
    with open(contract, encoding="utf-8") as fh:
        return json.load(fh)


def sweep(ffmpeg, src, contract, out_dir=None, mutations=None):
    """Mutate a clip and re-run the acceptance contract on each copy."""
    doc = _load_contract(contract)
    picked = list(mutations) if mutations else sorted(MUTATIONS)
    unknown = [m for m in picked if m not in MUTATIONS]
    if unknown:
        return {"ok": False, "error": "unknown mutations", "unknown": unknown}
    tmp = None
    work = out_dir
    if not work:
        tmp = tempfile.mkdtemp(prefix="sfx_fault_")
        work = tmp
    else:
        os.makedirs(work, exist_ok=True)
    rows = []
    try:
        for m in picked:
            ext = ".mp3" if m.startswith("mp3") else \
                  ".ogg" if m.startswith("ogg") else \
                  ".m4a" if m.startswith("aac") else ".wav"
            dst = os.path.join(work, m + ext)
            info = apply(ffmpeg, src, dst, m)
            if not info["ok"]:
                rows.append({"mutation": m, "ok": False, "error": info.get("error")})
                continue
            c = copy.deepcopy(doc)
            for a in c.get("assertions", []):
                a["id"] = os.path.basename(dst)
            result = CT.run(c, work, ffmpeg)
            failed = [x for x in result.get("results", []) if not x.get("ok")]
            broken = [{"id": x.get("id"), "constraint": c.get("feature"),
                       "observed": c.get("observed"), "rule": c.get("rule"),
                       "detail": c.get("detail")}
                      for x in failed for c in (x.get("checks") or [])
                      if not c.get("ok")]
            rows.append({"mutation": m, "ok": True,
                         "description": info["description"],
                         "verdict": result.get("verdict"),
                         "passed": result.get("passed", 0),
                         "failed": result.get("failed", 0),
                         "failed_assertions": broken,
                         "sha256": info["sha256"], "path": info["path"]})
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    survivors = [r["mutation"] for r in rows if r.get("verdict") == "PASS"]
    casualties = [r["mutation"] for r in rows if r.get("verdict") == "FAIL"]
    breaks = []
    for r in rows:
        if r.get("verdict") == "FAIL" and r.get("failed_assertions"):
            for f in r["failed_assertions"][:4]:
                breaks.append({"mutation": r["mutation"],
                               "constraint": f.get("constraint"),
                               "observed": f.get("observed"),
                               "detail": f.get("detail")})
    return {"ok": True, "source": os.path.abspath(src),
            "mutations_tested": len(rows), "survives": survivors,
            "fails": casualties, "survival_rate": round(len(survivors) / max(1, len(rows)), 3),
            "failure_boundary": breaks, "rows": rows,
            "note": "failure boundary under realistic delivery degradation; advisory"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("mutations", help="list available degradations")
    p = sub.add_parser("apply", help="apply one mutation")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("--mutation", required=True, choices=sorted(MUTATIONS))
    p = sub.add_parser("sweep", help="re-run a contract under every mutation")
    p.add_argument("src")
    p.add_argument("--contract", required=True)
    p.add_argument("--out")
    p.add_argument("--mutation", action="append", dest="mutations")
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "mutations":
        out = {"ok": True, "count": len(MUTATIONS),
               "mutations": [{"name": k, **v} for k, v in sorted(MUTATIONS.items())]}
    elif a.cmd == "apply":
        out = apply(a.ffmpeg if hasattr(a, "ffmpeg") else "ffmpeg",
                    a.src, a.dst, a.mutation)
    elif a.cmd == "sweep":
        out = sweep(a.ffmpeg, a.src, a.contract, a.out, a.mutations)
    else:
        ap.print_help()
        return 0
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
