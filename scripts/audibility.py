#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Will this sound be heard in the actual mix? (perceptual masking budget)

Generation tools answer "what does it sound like"; this answers "can it be
heard under dialogue/music/ambience" — the question audio directors actually
ask. Uses a simplified Bark-critical-band simultaneous masking model plus
temporal envelope overlap. All estimates, not measured psychoacoustics.

Model:
  - 24 Bark critical bands from 20 Hz to 20 kHz.
  - Each masker band's RMS level spreads to neighbouring bands with a
    triangular dB attenuation (~-25 dB at 1 Bark, -60 dB at 4 Bark).
  - Effective mask threshold per band = masker band energy + spread, minus
    the signal's own critical-band energy gives per-band SNR.
  - Audibility = energy-weighted fraction of bands where SNR > 0 dB,
    plus a temporal overlap factor (maskers only mask where they are active).
  - Suggested gain = dB needed to lift the weakest significant band above
    the mask, capped to +/-12 dB.

Commands:
  analyse SFX --mask MASK [--mask MASK2 ...] [--ffmpeg F] [--json OUT]
  budget  SFX --mask-db -10 --mask-type music    # synthetic flat masker
  bands                                           # list Bark bands
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

SR = 48000
FRAME = 2048
HOP = 512
# Bark band edges (Hz), 24 bands up to 20 kHz (Zwicker-style)
EDGES = [20, 100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270, 1480,
         1720, 2000, 2320, 2700, 3150, 3700, 4400, 5300, 6400, 7700,
         9500, 12000, 20000]


def _bands(sr):
    freqs = np.fft.rfftfreq(FRAME, 1.0 / sr)
    return [np.where((freqs >= EDGES[i]) & (freqs < EDGES[i + 1]))[0]
            for i in range(24)]


def _stft_bands(x, sr, groups):
    pad = np.pad(np.asarray(x, dtype=np.float64), (FRAME // 2, FRAME // 2), mode="reflect")
    frames = 1 + (len(pad) - FRAME) // HOP
    win = np.hanning(FRAME)
    energy = np.zeros((24, frames))
    for t in range(frames):
        spec = np.abs(np.fft.rfft(pad[t * HOP:t * HOP + FRAME] * win)) ** 2
        for b, idx in enumerate(groups):
            if len(idx):
                energy[b, t] = float(np.mean(spec[idx]))
    return energy


def _spread_matrix():
    """24x24 dB attenuation: how much band j masks band i."""
    m = np.full((24, 24), -80.0)
    for i in range(24):
        for j in range(24):
            d = abs(i - j)
            m[i, j] = 0.0 if d == 0 else max(-60.0, -12.0 * d ** 1.35)
    return m


def _masked_energy(mask_e, spread):
    """Per-frame mask threshold per band after spectral spreading.

    Spreading happens in the dB domain as a max-plus convolution: the mask
    at band i is the loudest spread contribution from any band j, never a
    linear sum (summing dB values is physically wrong).
    """
    db = 10.0 * np.log10(mask_e + 1e-12)              # (24, frames)
    # spread[i,j] + db[j,t] -> (24, 24, frames), take max over j
    combined = spread[:, :, None] + db[None, :, :]
    return 10.0 ** (np.max(combined, axis=1) / 10.0)


def _temporal_overlap(sig_e, mask_e):
    """Fraction of signal frames where a masker is also active."""
    s = sig_e.sum(axis=0)
    m = mask_e.sum(axis=0)
    active = s > max(1e-12, float(np.max(s)) * 1e-4)
    mask_active = m > max(1e-12, float(np.max(m)) * 1e-4)
    if not np.any(active):
        return 0.0
    return float(np.mean(mask_active[active]))


def analyse(ffmpeg, sfx, maskers, gain_db=0.0, synthetic=None):
    sig, sr = IA.decode(ffmpeg, sfx, SR)
    groups = _bands(sr)
    spread = _spread_matrix()
    sig_e = _stft_bands(sig, sr, groups)
    if gain_db:
        sig_e = sig_e * (10 ** (gain_db / 10.0))
    mask_e = np.zeros_like(sig_e)
    sources = []
    for m in maskers:
        x, msr = IA.decode(ffmpeg, m, SR)
        e = _stft_bands(x, msr, groups)
        if e.shape[1] < mask_e.shape[1]:
            e = np.pad(e, ((0, 0), (0, mask_e.shape[1] - e.shape[1])))
        mask_e += e[:, :mask_e.shape[1]]
        sources.append(os.path.basename(m))
    if synthetic:
        kind, level = synthetic
        base = 10 ** (level / 10.0)
        if kind == "music":
            weights = np.array([0.3, 0.5, 0.8, 1.0, 1.0, 0.9, 0.8, 0.6,
                                0.5, 0.4, 0.4, 0.3, 0.3, 0.3, 0.2, 0.2,
                                0.2, 0.1, 0.1, 0.1, 0.1, 0.05, 0.05, 0.05])
        elif kind == "speech":
            weights = np.array([0.1, 0.2, 0.4, 0.7, 1.0, 1.0, 0.9, 0.8,
                                0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0.05] +
                               [0.02] * 8)
        else:  # noise
            weights = np.ones(24) * 0.5
        mask_e += (weights[:, None] * base * np.ones((1, sig_e.shape[1])))
        sources.append("synthetic:%s@%sdB" % (kind, level))

    masked = _masked_energy(mask_e, spread)
    snr_db = 10.0 * np.log10((sig_e + 1e-12) / (masked + 1e-12))
    sig_total = sig_e.sum(axis=0)
    active = sig_total > max(1e-12, float(np.max(sig_total)) * 1e-3)
    per_band = {}
    for b in range(24):
        vals = snr_db[b, active] if np.any(active) else snr_db[b, :]
        per_band["%d-%d" % (EDGES[b], EDGES[b + 1])] = round(float(np.mean(vals)), 2)
    vals = snr_db[:, active] if np.any(active) else snr_db
    # Audible = fraction of signal energy in bands above mask.
    weights = sig_e[:, active] if np.any(active) else sig_e
    audible_mask = vals > 0
    denom = float(weights.sum()) or 1.0
    audible = float(weights[audible_mask].sum()) / denom
    overlap = _temporal_overlap(sig_e, mask_e)
    median_snr = round(float(np.median(vals)), 2)
    # A short transient can carry most of the energy while the bulk of the
    # time-frequency cells sit far below the mask. Penalise by the median
    # margin so a click under loud music is not scored as fully audible.
    margin = max(0.1, min(1.0, (median_snr + 20.0) / 25.0))
    score = round(audible * overlap * margin * 100.0, 2)

    # Suggested gain: lift the 75th-percentile band SNR to +3 dB.
    target = np.percentile(vals, 75)
    suggest = round(max(-12.0, min(12.0, 3.0 - float(target))), 1)
    verdict = "AUDIBLE" if score >= 60 else "MARGINAL" if score >= 30 else "MASKED"
    return {"ok": True, "sfx": os.path.abspath(sfx), "maskers": sources,
            "audibility_score": score, "verdict": verdict,
            "audible_energy_fraction": round(audible, 4),
            "temporal_overlap": round(overlap, 4),
            "median_snr_db": median_snr,
            "suggested_gain_db": suggest,
            "per_band_snr_db": per_band,
            "note": "simplified Bark spread model; advisory only, not measured psychoacoustics"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("analyse")
    p.add_argument("sfx")
    p.add_argument("--mask", action="append", default=[])
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--json", dest="json_out")
    p = sub.add_parser("budget")
    p.add_argument("sfx")
    p.add_argument("--mask-db", type=float, default=-10.0)
    p.add_argument("--mask-type", choices=["music", "speech", "noise"], default="music")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--json", dest="json_out")
    sub.add_parser("bands")
    a = ap.parse_args(argv)
    if a.cmd == "bands":
        out = {"ok": True, "bands": [{"index": i, "low_hz": EDGES[i],
                                      "high_hz": EDGES[i + 1]}
                                     for i in range(24)]}
    elif a.cmd == "budget":
        out = analyse(a.ffmpeg, a.sfx, [], synthetic=(a.mask_type, a.mask_db))
    else:
        out = analyse(a.ffmpeg, a.sfx, a.mask)
    if getattr(a, "json_out", None):
        with open(a.json_out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
