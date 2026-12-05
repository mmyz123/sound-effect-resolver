#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Composite sound design: stack layers at the same time with a shared bus.

`compose.py` places sounds along a timeline. This tool does the other half of
sound design: several sources at the same moment, each with its own gain, pan,
EQ and offset, summed through one compressor/limiter/loudness bus. That is how
a convincing impact, weapon shot or UI confirmation is actually built — one
sample rarely carries the whole impression.

  python scripts/layer_stack.py design.json --out boss_hit.wav

Design JSON:
  {
    "name": "boss_hit",
    "layers": [
      {"source": "bank:battle_explode_grenade", "gain_db": -2,
       "pan": 0, "highpass_hz": 60, "lowpass_hz": 3000},
      {"source": "./crack.wav", "gain_db": -6, "pan": 0.3, "at_ms": 12},
      {"source": "query:metallic ring", "gain_db": -12, "pan": -0.4}
    ],
    "bus": {"compress": true, "lufs": -16, "tp": -1.5, "sr": 48000}
  }

Sources: a file path, `bank:<id>` or `query:<text>`. ffmpeg + stdlib only.
"""

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import audio_post as AP  # noqa: E402
import inspect_audio as IA  # noqa: E402


def _run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s" % p.stderr.strip()[-600:])


def _resolve_source(src, library, tmpdir, ffmpeg):
    src = str(src)
    if src.startswith("bank:"):
        import procedural_bank as PB
        bid = src.split(":", 1)[1]
        entry = next((e for e in PB.load_bank()["entries"] if e["id"] == bid), None)
        if not entry:
            raise ValueError("unknown bank id: %s" % bid)
        path = os.path.join(tmpdir, "bank_" + bid + ".wav")
        PB.render_wav(entry, path)
        return path
    if src.startswith("query:"):
        import resolve as R
        q = src.split(":", 1)[1]
        result = R.resolve(q, library, commercial=False, duration=2.0,
                           output=None, provider="auto", no_write_back=True,
                           sr=48000)
        return result["path"]
    if not os.path.isfile(src):
        raise FileNotFoundError(src)
    return src


def _layer_filter(layer):
    parts = []
    hp = layer.get("highpass_hz")
    lp = layer.get("lowpass_hz")
    if hp:
        parts.append("highpass=f=%.1f" % float(hp))
    if lp:
        parts.append("lowpass=f=%.1f" % float(lp))
    gain = float(layer.get("gain_db", 0.0))
    if abs(gain) > 1e-6:
        parts.append("volume=%+.3fdB" % gain)
    pan = max(-1.0, min(1.0, float(layer.get("pan", 0.0))))
    left = math.sqrt((1.0 - pan) / 2.0)
    right = math.sqrt((1.0 + pan) / 2.0)
    parts.append("pan=stereo|c0=%.5f*c0|c1=%.5f*c0" % (left, right))
    at = float(layer.get("at_ms", 0.0))
    if at > 0:
        parts.append("adelay=%d|%d" % (int(at), int(at)))
    return ",".join(parts)


def render_stack(design, out, library=None, ffmpeg="ffmpeg", workdir=None):
    """Render a layer-stack design; returns a report with measured output."""
    layers = design.get("layers") or []
    if not layers:
        raise ValueError("design has no layers")
    bus = design.get("bus") or {}
    sr = int(bus.get("sr", 48000))
    tmpdir = workdir or tempfile.mkdtemp(prefix="sfx_layers_")
    os.makedirs(tmpdir, exist_ok=True)
    library = library or os.path.join(HERE, "..", "library", "index.json")

    rendered = []
    for i, layer in enumerate(layers):
        src = _resolve_source(layer.get("source"), library, tmpdir, ffmpeg)
        dst = os.path.join(tmpdir, "layer_%02d.wav" % i)
        _run([ffmpeg, "-y", "-v", "error", "-i", src, "-af",
              _layer_filter(layer), "-ac", "2", "-ar", str(sr),
              "-c:a", "pcm_f32le", dst])
        rendered.append({"index": i, "source": src, "params": layer,
                         "filter": _layer_filter(layer), "file": dst})

    mixed = os.path.join(tmpdir, "mixed.wav")
    ins, labels = [], []
    for i, r in enumerate(rendered):
        ins += ["-i", r["file"]]
        labels.append("[%d:a]" % i)
    chain = "".join(labels) + "amix=inputs=%d:duration=longest:normalize=0" % len(labels)
    if bus.get("compress", True):
        chain += ",acompressor=threshold=-14dB:ratio=3:attack=10:release=120"
    chain += ",alimiter=limit=0.95:level=false[out]"
    _run([ffmpeg, "-y", "-v", "error"] + ins +
         ["-filter_complex", chain, "-map", "[out]", "-ar", str(sr),
          "-c:a", "pcm_f32le", mixed])

    tp = float(bus.get("tp", -1.5))
    if bus.get("lufs") is not None:
        AP.normalize(ffmpeg, mixed, out, lufs=float(bus["lufs"]), tp=tp)
        # Limiting inside the mix graph happens before loudnorm; resampling on
        # the way out can overshoot by ~0.1 dB. A final capped pass keeps the
        # delivered file under its true-peak ceiling with a little margin.
        safe = out + ".safe.wav"
        _run([ffmpeg, "-y", "-v", "error", "-i", out, "-af",
              "alimiter=limit=%.5f:level=false" % (10 ** (tp / 20.0) * 0.97),
              "-ar", str(sr), "-c:a", "pcm_s24le", safe])
        os.replace(safe, out)
    else:
        shutil.copyfile(mixed, out)

    feat = IA.analyze(out, ffmpeg)
    report = {
        "name": design.get("name") or "layer_stack",
        "output": os.path.abspath(out),
        "layers": [{"index": r["index"], "source": r["source"],
                    "params": r["params"], "filter": r["filter"]}
                   for r in rendered],
        "bus": bus,
        "duration_ms": feat["duration_ms"],
        "lufs": feat["lufs"], "true_peak_dbtp": feat["true_peak_dbtp"],
        "peak_dbfs": feat["peak_dbfs"],
        "quality": IA.quality_score(feat),
        "flags": feat["flags"],
    }
    if not workdir:
        shutil.rmtree(tmpdir, ignore_errors=True)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("design", help="JSON design file")
    ap.add_argument("--out", required=True)
    ap.add_argument("--library")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        with open(a.design, encoding="utf-8") as f:
            design = json.load(f)
        r = render_stack(design, a.out, a.library, a.ffmpeg)
        r["ok"] = True
        print(json.dumps(r if a.json else {
            "ok": True, "output": r["output"], "layers": len(r["layers"]),
            "duration_ms": r["duration_ms"], "lufs": r["lufs"],
            "quality": r["quality"]["score"], "flags": r["flags"],
        }, ensure_ascii=False, indent=2))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
