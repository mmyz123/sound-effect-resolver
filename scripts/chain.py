"""Deterministic, declarative DSP chains stored as .sfxchain JSON.

Standard CLI: chain.py describe | validate SPEC.json | run SRC --spec SPEC.json --out OUT.wav
Output: JSON on stdout. Ops: gain, fade, trim, pad, reverse, lowpass, highpass,
echo, distortion, normalize. Requires only numpy (+ ffmpeg for normalize).
"""
import argparse
import hashlib
import json
import os
import tempfile
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import reverb_room as RV  # noqa: E402
import spatialize as SP  # noqa: E402
import audio_post as AP  # noqa: E402

SCHEMA = "sfx.chain.v1"


def spec_hash(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True,
                                     ensure_ascii=False).encode()).hexdigest()[:16]


def validate(spec):
    errs = []
    if not isinstance(spec, dict):
        return {"ok": False, "errors": ["spec must be a JSON object"]}
    if spec.get("schema", SCHEMA) != SCHEMA:
        errs.append("unsupported schema: %s" % spec.get("schema"))
    ops = spec.get("ops")
    if not isinstance(ops, list) or not ops:
        errs.append("ops must be a non-empty array")
        ops = []
    known = {"gain", "fade", "trim", "pad", "reverse", "lowpass",
             "highpass", "echo", "distortion", "normalize"}
    for i, op in enumerate(ops):
        if not isinstance(op, dict) or not op.get("op"):
            errs.append("ops[%d] needs an op name" % i)
            continue
        name = op["op"]
        if name not in known:
            errs.append("ops[%d] unknown op %r" % (i, name))
            continue
        if name == "gain" and "db" not in op:
            errs.append("ops[%d].gain needs db" % i)
        if name == "fade" and not any(k in op for k in ("in_ms", "out_ms")):
            errs.append("ops[%d].fade needs in_ms or out_ms" % i)
        if name == "trim" and "start_ms" not in op and "end_ms" not in op:
            errs.append("ops[%d].trim needs start_ms or end_ms" % i)
        if name in ("lowpass", "highpass") and "hz" not in op:
            errs.append("ops[%d].%s needs hz" % (i, name))
        if name == "echo" and "delay_ms" not in op:
            errs.append("ops[%d].echo needs delay_ms" % i)
        if name == "normalize":
            if not isinstance(op.get("lufs", -16), (int, float)):
                errs.append("ops[%d].normalize lufs must be numeric" % i)
    return {"ok": not errs, "errors": errs, "ops": [o.get("op") for o in ops
                                                    if isinstance(o, dict)],
            "hash": spec_hash(spec)}


def _eq(x, sr, hz, high=False):
    n = len(x)
    if n == 0:
        return x
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    hz = max(20.0, min(float(hz), sr * 0.49))
    mag = 1.0 / np.sqrt(1.0 + (f / hz) ** 4)
    if high:
        mag = np.sqrt(np.maximum(0.0, 1.0 - mag ** 2))
    return np.fft.irfft(spec * mag, n)


def _apply_op(x, sr, op, ffmpeg):
    name = op["op"]
    if name == "gain":
        return x * 10 ** (float(op["db"]) / 20.0), {"db": op["db"]}
    if name == "fade":
        n = len(x)
        a = max(0, int(sr * float(op.get("in_ms", 0)) / 1000.0))
        b = max(0, int(sr * float(op.get("out_ms", 0)) / 1000.0))
        env = np.ones(n)
        if a > 0 and n > 0:
            env[:min(a, n)] = np.linspace(0, 1, min(a, n))
        if b > 0 and n > 0:
            env[max(0, n - b):] *= np.linspace(1, 0, min(b, n))
        return x * env, {"in_ms": op.get("in_ms", 0), "out_ms": op.get("out_ms", 0)}
    if name == "trim":
        a = max(0, int(sr * float(op.get("start_ms", 0)) / 1000.0))
        z = len(x) if op.get("end_ms") is None else min(len(x), int(
            sr * float(op["end_ms"]) / 1000.0))
        return x[a:max(a, z)], {"start_ms": op.get("start_ms", 0),
                                "end_ms": op.get("end_ms")}
    if name == "pad":
        z = max(0, int(sr * float(op.get("ms", 0)) / 1000.0))
        return np.pad(x, (0, z)), {"ms": op.get("ms", 0)}
    if name == "reverse":
        return x[::-1].copy(), {}
    if name in ("lowpass", "highpass"):
        return _eq(x, sr, op["hz"], high=(name == "highpass")), {"hz": op["hz"]}
    if name == "echo":
        d = max(1, int(sr * float(op["delay_ms"]) / 1000.0))
        fb = float(op.get("feedback", 0.3))
        mix = float(op.get("mix", 0.3))
        out = x.copy()
        taps = int(op.get("taps", 4))
        for k in range(1, taps + 1):
            start = k * d
            if start >= len(out):
                break
            out[start:] += x[:len(out) - start] * (mix * (fb ** (k - 1)))
        peak = float(np.max(np.abs(out))) or 1.0
        if peak > 0.98:
            out = out * (0.98 / peak)
        return out, {"delay_ms": op["delay_ms"], "feedback": fb, "mix": mix}
    if name == "distortion":
        amt = max(0.0, float(op.get("amount", 0.2)))
        drive = 1.0 + 12.0 * amt
        return np.tanh(x * drive) / np.tanh(drive), {"amount": amt}
    if name == "normalize":
        if len(x) == 0:
            return x, {"skipped": "empty"}
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a.wav"), os.path.join(d, "b.wav")
            RV.write_wav(a, x, sr)
            AP.normalize(ffmpeg, a, b,
                         lufs=float(op.get("lufs", -16)),
                         tp=float(op.get("tp", -1.5)))
            y, _sr = SP.decode(ffmpeg, b, sr)
        return y, {"lufs": op.get("lufs", -16), "tp": op.get("tp", -1.5)}
    raise ValueError("unsupported op: %s" % name)


def apply(sig, sr, spec, ffmpeg="ffmpeg"):
    v = validate(spec)
    if not v["ok"]:
        raise ValueError("invalid chain: %s" % "; ".join(v["errors"]))
    x = np.asarray(sig, dtype=np.float64).copy()
    steps = []
    for op in spec["ops"]:
        before = round(float(np.sqrt(np.mean(x * x))) if len(x) else 0.0, 6)
        x, info = _apply_op(x, sr, op, ffmpeg)
        steps.append({"op": op["op"], "before_rms": before,
                      "after_rms": round(float(np.sqrt(np.mean(x * x)))
                                         if len(x) else 0.0, 6),
                      "info": info})
    return x, {"ok": True, "hash": v["hash"], "samples": len(x),
               "steps": steps}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("describe")
    vp = sub.add_parser("validate")
    vp.add_argument("spec")
    rp = sub.add_parser("run")
    rp.add_argument("src")
    rp.add_argument("--spec", required=True)
    rp.add_argument("--out", required=True)
    rp.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    if a.cmd == "describe":
        print(json.dumps({"ok": True, "schema": SCHEMA,
                          "ops": ["gain", "fade", "trim", "pad", "reverse",
                                  "lowpass", "highpass", "echo", "distortion",
                                  "normalize"]}, ensure_ascii=False))
        return 0
    spec = json.load(open(a.spec, encoding="utf-8"))
    if a.cmd == "validate":
        print(json.dumps(validate(spec), ensure_ascii=False))
        return 0
    sig, sr = SP.decode(a.ffmpeg, a.src, 48000)
    out, rep = apply(sig, sr, spec, a.ffmpeg)
    info = RV.write_wav(a.out, out, sr)
    rep["output"] = info
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
