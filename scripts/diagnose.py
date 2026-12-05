#!/usr/bin/env python3
"""Explain what is wrong with a sound and which tool fixes it.

Diagnosis is rule-based over the measurable features already emitted by
inspect_audio (no model, no network). Every finding carries the evidence that
triggered it and a concrete next command, so 'sounds bad' becomes an actionable
list. Findings are advisory: a flagged clip may still be artistically correct.
"""
import argparse
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inspect_audio as IA  # noqa: E402


def _band(f, word):
    total = 0.0
    for k, v in (f.get("bands") or {}).items():
        if word in k:
            total += float(v)
    return total


def diagnose(path, target_lufs=-16.0, ffmpeg="ffmpeg"):
    if not os.path.exists(path):
        return {"ok": False, "error": "FILE_NOT_FOUND", "path": path}
    f = IA.analyze(path, ffmpeg=ffmpeg)
    findings = []
    flags = set(f.get("flags", []))

    def add(code, severity, evidence, cause, fix):
        findings.append({"code": code, "severity": severity, "evidence": evidence,
                         "cause": cause, "fix": fix})

    if "CLIPPING" in flags or f["peak_dbfs"] > -0.3:
        add("CLIPPING", "high", {"peak_dbfs": f["peak_dbfs"]},
            "Samples hit the ceiling; the waveform is flattened.",
            "audio_repair.py %s --out <fixed.wav> --declip" % path)
    if "DC_OFFSET" in flags or abs(f["dc_offset"]) > 0.001:
        add("DC_OFFSET", "medium", {"dc_offset": f["dc_offset"]},
            "A constant offset wastes headroom and can cause a click at loop points.",
            "audio_repair.py %s --out <fixed.wav> --dc" % path)
    if "NEAR_SILENCE" in flags or f["rms_dbfs"] < -55:
        add("NEAR_SILENCE", "high", {"rms_dbfs": f["rms_dbfs"]},
            "The clip is near silence; check the source before applying gain.",
            "alter_audio.py %s --out <fixed.wav> --louder" % path)
    if "TOO_SHORT" in flags:
        add("TOO_SHORT", "medium", {"duration_ms": f["duration_ms"]},
            "Very short clips cannot carry reliable integrated loudness.",
            "audio_post.py normalize uses a short-clip fallback; inspect before delivery.")
    if f["crest_factor_db"] > 18 and f["attack_ms"] < 4 and f["duration_ms"] < 800:
        add("CLICK_RISK", "medium", {"crest_factor_db": f["crest_factor_db"],
                                     "attack_ms": f["attack_ms"]},
            "Near-instant attack with a single dominant spike reads as a click.",
            "alter_audio.py %s --out <fixed.wav> --soften" % path)
    low = _band(f, "low") + _band(f, "sub")
    high = _band(f, "high") + _band(f, "air")
    if low > 0.65 and f["spectral_centroid_hz"] < 1300:
        add("MUDDY", "medium", {"low_energy_ratio": round(low, 3),
                                "centroid_hz": f["spectral_centroid_hz"]},
            "Most energy sits below 500 Hz and the spectrum is dark.",
            "alter_audio.py %s --out <fixed.wav> --brighter --amount 0.6" % path)
    if high > 0.5 and f["spectral_centroid_hz"] > 4500:
        add("HARSH", "medium", {"high_energy_ratio": round(high, 3),
                                "centroid_hz": f["spectral_centroid_hz"]},
            "Top end dominates; likely hiss or sibilance.",
            "alter_audio.py %s --out <fixed.wav> --darker --amount 0.6" % path)
    if _band(f, "sub") > 0.35 and f["decay_ms"] > 400:
        add("BOOMY", "low", {"sub_ratio": round(_band(f, "sub"), 3),
                             "decay_ms": f["decay_ms"]},
            "Long low-frequency tail can mask dialogue.",
            "ducking.py <voice.wav> %s --out-dir <ducked/>" % path)
    if low < 0.08 and f["spectral_flatness"] > 0.3:
        add("THIN", "low", {"low_energy_ratio": round(low, 3),
                            "flatness": f["spectral_flatness"]},
            "Little body; noise-like spectrum.",
            "alter_audio.py %s --out <fixed.wav> --punchy --amount 0.5" % path)
    if f["lufs"] is not None and abs(f["lufs"] - target_lufs) > 2.0:
        add("LOUDNESS_MISMATCH", "medium", {"lufs": f["lufs"], "target": target_lufs},
            "Integrated loudness differs from the requested target.",
            "audio_post.py normalize %s --out <out.wav> --lufs %s" % (path, target_lufs))
    if f["true_peak_dbtp"] is not None and f["true_peak_dbtp"] > -1.0:
        add("TRUE_PEAK_HIGH", "medium", {"true_peak_dbtp": f["true_peak_dbtp"]},
            "True peak exceeds a common -1 dBTP ceiling.",
            "audio_post.py normalize %s --out <out.wav> --tp -1.5" % path)
    if "VERY_LOUD" in flags:
        add("VERY_LOUD", "high", {"peak_dbfs": f["peak_dbfs"]},
            "Headroom is exhausted; later processing will clip.",
            "audio_post.py normalize %s --out <out.wav> --lufs -18" % path)

    # stereo phase check (decode to 2-D array when ffmpeg is present)
    phase = None
    if shutil.which(ffmpeg) and os.path.getsize(path) < 40 * 1024 * 1024:
        try:
            sig, sr = IA.decode(ffmpeg, path, 22050)
            import numpy as np
            arr = np.asarray(sig, dtype=np.float64)
            if arr.ndim == 2 and arr.shape[0] == 2 and arr.shape[1] > 256:
                a, b = arr[0], arr[1]
                denom = float(np.sqrt(np.sum(a * a) * np.sum(b * b))) or 1.0
                phase = round(float(np.sum(a * b) / denom), 3)
                if phase < 0.2:
                    add("WIDE_OR_OUT_OF_PHASE", "medium", {"correlation": phase},
                        "Channels are decorrelated or inverted; mono playback may cancel.",
                        "check the source with inspect_audio.py compare before delivery.")
        except Exception:
            pass

    severity_rank = {"high": 0, "medium": 1, "low": 2}
    findings.sort(key=lambda x: severity_rank.get(x["severity"], 3))
    return {"ok": True, "file": os.path.abspath(path), "features": f,
            "phase_correlation": phase, "findings": findings,
            "verdict": "FAIL" if any(x["severity"] == "high" for x in findings)
                       else ("WARN" if findings else "OK"),
            "note": "rule-based advisory findings, not an aesthetic judgement"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--target-lufs", type=float, default=-16.0)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    out = [diagnose(p, a.target_lufs, a.ffmpeg) for p in a.files]
    print(json.dumps(out if len(out) > 1 else out[0], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
