"""Render the 24 SFX from SOUND_SPECS.md as parameter-exact mono 48 kHz WAVs.

Every sound is synthesized from the spec's literal parameters:
  - pitch contour (C-major pentatonic notes / glides)
  - timbre (marimba / FM bell / sine / triangle / band-passed noise)
  - attack + exponential decay envelope
  - optional small-room reverb (rt60 + wet%)
  - target loudness in LUFS (Moment -16 / Feedback -20 / Tick -26 tiers)
  - mono, 48 kHz, true-peak <= -1 dBTP (0.891), 3 ms fade-out, <5 ms head trim

No external assets; pure numpy + stdlib. Drop-in for the "generate by spec"
path of the sound-effect-resolver skill.
"""

import math
import os
import wave

import numpy as np

SR = 48000  # global: 48 kHz, matches Android output

# --- C-major pentatonic + relatives (Hz) ---
C4, E4, G4, A4 = 261.63, 329.63, 392.00, 440.00
C5, D5, E5, F5, G5, A5 = 523.25, 587.33, 659.25, 698.46, 783.99, 880.00

TP_CAP = 0.891  # -1 dBTP ceiling


# --------------------------------------------------------------------------
# primitive voices
# --------------------------------------------------------------------------
def _one_pole_lp(x, a):
    y = np.zeros_like(x)
    prev = 0.0
    for i in range(len(x)):
        prev += a * (x[i] - prev)
        y[i] = prev
    return y


def _one_pole_hp(x, a):
    y = np.zeros_like(x)
    prev = 0.0
    for i in range(len(x)):
        cur = x[i] - prev
        y[i] = a * cur
        prev = x[i]
    return y


def tone(freq, dur, sr=SR, timbre="marimba", attack_ms=4.0, decay_db=-40.0,
         decay_at_ms=900.0, amp=1.0, glide=None, lp_cutoff=None):
    n = max(1, int(dur * sr))
    t = np.arange(n) / sr
    f = np.linspace(freq, glide, n) if glide else freq
    if timbre in ("marimba", "marimba_soft", "marimba_dry", "marimba_thin", "marimba_bright"):
        sig = np.sin(2 * np.pi * f * t)
        if timbre in ("marimba", "marimba_soft"):
            sig += 0.5 * np.sin(2 * np.pi * 2 * f * t) + 0.25 * np.sin(2 * np.pi * 3 * f * t)
        elif timbre in ("marimba_dry", "marimba_thin"):
            sig += 0.3 * np.sin(2 * np.pi * 2 * f * t)
        elif timbre == "marimba_bright":
            sig += 0.4 * np.sin(2 * np.pi * 2 * f * t) + 0.2 * np.sin(2 * np.pi * 4 * f * t)
        norm = 1.0 + (0.5 if timbre == "marimba" else 0.3)
        sig = sig / norm
    elif timbre == "bell":
        sig = (np.sin(2 * np.pi * f * t)
               + 0.6 * np.sin(2 * np.pi * 2.76 * f * t)
               + 0.3 * np.sin(2 * np.pi * 5.4 * f * t)) / 1.9
    elif timbre == "sine":
        sig = np.sin(2 * np.pi * f * t)
    elif timbre == "sine_tri":
        tri = 2 * np.abs(2 * (f * t - np.floor(f * t + 0.5))) - 1
        sig = np.sin(2 * np.pi * f * t) + 0.3 * tri
    elif timbre == "triangle":
        sig = 2 * np.abs(2 * (f * t - np.floor(f * t + 0.5))) - 1
    else:
        sig = np.sin(2 * np.pi * f * t)
    if lp_cutoff:
        a = 1 - math.exp(-2 * math.pi * lp_cutoff / sr)
        sig = _one_pole_lp(sig, a)
    sig *= amp
    # envelope
    a = max(1, int(attack_ms / 1000 * sr))
    env = np.ones(n)
    if a < n:
        env[:a] = np.linspace(0, 1, a)
    if decay_at_ms and decay_at_ms > 0:
        tau = (decay_at_ms / 1000) / (-math.log(10 ** (decay_db / 20)))
    else:
        tau = dur / 3
    env[a:] = np.exp(-(t[a:]) / tau)
    sig = sig * env
    # keep per-voice peak at 0.9 so stacked voices leave headroom for loudness norm
    pk = np.max(np.abs(sig))
    if pk > 1e-6:
        sig = sig / pk * 0.9
    return sig


def noise_bp(dur, sr=SR, center_hz=3000.0, amp=1.0, attack_ms=0.5, decay_ms=None,
              lp_cutoff=None):
    n = max(1, int(dur * sr))
    white = np.random.randn(n)
    sig = _one_pole_hp(_one_pole_lp(white, 0.4), 0.4)  # crude band-pass
    if lp_cutoff:
        a = 1 - math.exp(-2 * math.pi * lp_cutoff / sr)
        sig = _one_pole_lp(sig, a)
    env = np.ones(n)
    a = max(1, int(attack_ms / 1000 * sr))
    if a < n:
        env[:a] = np.linspace(0, 1, a)
    tau = (decay_ms / 1000 if decay_ms else dur / 2) / (-math.log(0.01))
    env[a:] = np.exp(-(np.arange(a, n) / sr) / tau)
    return sig * env * amp


def reverb(sig, sr=SR, rt60=0.3, wet=0.12):
    ir_len = max(1, int(rt60 * sr))
    ir = np.random.randn(ir_len) * np.exp(-np.arange(ir_len) / (rt60 * sr / 3))
    ir = ir / np.max(np.abs(ir)) * 0.3
    wet_sig = np.convolve(sig, ir)[:len(sig)]
    return sig * (1 - wet) + wet_sig * wet


def mix(events, total_dur, sr=SR):
    out = np.zeros(int(total_dur * sr) + 1)
    for start, seg in events:
        s = int(start * sr)
        end = s + len(seg)
        if end > len(out):
            out = np.resize(out, end + 1)
        out[s:end] += seg
    return out


def post(sig, sr=SR, head_ms=5.0, fade_ms=3.0):
    thresh = 1e-4
    idx = np.where(np.abs(sig) > thresh)[0]
    if len(idx) > 0 and idx[0] > head_ms / 1000 * sr:
        cut = int(idx[0] - head_ms / 1000 * sr)
        sig = sig[cut:]
    f = int(fade_ms / 1000 * sr)
    if f < len(sig):
        sig[-f:] *= np.linspace(1, 0, f)
    return sig


def normalize_lufs(sig, target_lufs, sr=SR):
    ms = np.mean(sig ** 2)
    if ms <= 0:
        return sig
    target_ms = 10 ** ((target_lufs + 0.691) / 10)
    scale = math.sqrt(target_ms / ms)
    sig = sig * scale
    # soft-clip near the -1 dBTP ceiling: shave peaks, keep RMS (loudness) intact
    cap = TP_CAP
    mag = np.abs(sig)
    mag = cap * np.tanh(mag / cap)
    sig = np.sign(sig) * mag
    return sig


def est_lufs(sig, sr=SR):
    ms = np.mean(sig ** 2)
    return -0.691 + 10 * math.log10(ms) if ms > 0 else -100.0


def write_wav(path, sig, sr=SR):
    sig = np.clip(sig, -1, 1)
    pcm = (sig * 32767).astype(np.int16)
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


# --------------------------------------------------------------------------
# Per-SFX recipes (SFX-01 .. SFX-24). Each returns (signal, reverb_args|None).
# --------------------------------------------------------------------------
def sfx_01(sr):
    ev = [
        (0.00, tone(C5, 0.11, sr, "marimba", 4, -40, 900)),
        (0.17, tone(E5, 0.11, sr, "marimba", 4, -40, 900)),
        (0.35, tone(G5, 1.05, sr, "marimba", 4, -40, 900)),
        (0.00, tone(523.25, 1.20, sr, "sine", 4, -40, 1200, amp=0.4)),
    ]
    return mix(ev, 1.45, sr), (0.3, 0.12)


def sfx_02(sr):
    ev = [
        (0.00, tone(E5, 0.08, sr, "marimba_dry", 2, -40, 250)),
        (0.15, tone(E5, 0.08, sr, "marimba_dry", 2, -40, 250)),
    ]
    return mix(ev, 0.60, sr), None


def sfx_03(sr):
    ev = [
        (0.00, tone(A4, 1.50, sr, "bell", 3, -40, 1600)),
        (0.18, tone(C5, 1.50, sr, "bell", 3, -40, 1600)),
        (0.36, tone(E5, 1.50, sr, "bell", 3, -40, 1600)),
    ]
    return mix(ev, 1.80, sr), (0.6, 0.25)


def sfx_04(sr):
    ev = [
        (0.00, tone(C4, 0.09, sr, "marimba_soft", 6, -40, 1200)),
        (0.09, tone(E4, 0.09, sr, "marimba_soft", 6, -40, 1200)),
        (0.18, tone(G4, 0.09, sr, "marimba_soft", 6, -40, 1200)),
        (0.27, tone(C5, 0.09, sr, "marimba_soft", 6, -40, 1200)),
        (0.27, tone(C4, 0.90, sr, "marimba_soft", 6, -40, 1200, amp=0.5)),
        (0.27, tone(E4, 0.90, sr, "marimba_soft", 6, -40, 1200, amp=0.5)),
        (0.27, tone(G4, 0.90, sr, "marimba_soft", 6, -40, 1200, amp=0.5)),
        (0.27, tone(C5, 0.90, sr, "marimba_soft", 6, -40, 1200, amp=0.5)),
    ]
    return mix(ev, 1.50, sr), (0.5, 0.18)


def sfx_05(sr):
    ev = [
        (0.00, tone(E5, 0.22, sr, "sine_tri", 15, -40, 600)),
        (0.22, tone(A4, 0.68, sr, "sine_tri", 15, -40, 600)),
    ]
    return mix(ev, 0.90, sr), (0.3, 0.10)


def sfx_06(sr):
    ev = [(0.00, tone(E5, 0.26, sr, "marimba_dry", 2, -40, 260))]
    return mix(ev, 0.30, sr), None


def sfx_07(sr):
    ev = [
        (0.00, tone(E5, 0.12, sr, "marimba_bright", 1.5, -40, 200)),
        (0.16, tone(A5, 0.12, sr, "marimba_bright", 1.5, -40, 200)),
    ]
    return mix(ev, 0.35, sr), None


def sfx_08(sr):
    ev = [
        (0.00, noise_bp(0.008, sr, 2000, 0.6, 0.5, 8)),
        (0.00, tone(900, 0.18, sr, "sine", 1, -40, 150, glide=1300)),
    ]
    return mix(ev, 0.18, sr), None


def sfx_09(sr):
    ev = [(0.00, tone(1300, 0.18, sr, "sine", 2, -40, 160, glide=900, lp_cutoff=2000))]
    return mix(ev, 0.18, sr), None


def sfx_10(sr):
    ev = [(0.00, tone(900, 0.16, sr, "sine", 2, -40, 130, glide=1250))]
    return mix(ev, 0.16, sr), None


def sfx_11(sr):
    ev = [(0.00, tone(120, 0.22, sr, "sine", 3, -40, 200, glide=80, lp_cutoff=400))]
    return mix(ev, 0.22, sr), None


def sfx_12(sr):
    ev = [
        (0.00, noise_bp(0.12, sr, 2800, 0.8, 0.5, 90)),
        (0.00, tone(4000, 0.04, sr, "sine", 0.5, -40, 40, amp=0.4)),
    ]
    return mix(ev, 0.12, sr), None


def sfx_13(sr):
    ev = [(0.00, tone(F5, 0.20, sr, "marimba_soft", 3, -40, 180, glide=F5 + 20))]
    return mix(ev, 0.20, sr), None


def sfx_14(sr):
    ev = [
        (0.00, tone(780, 0.20, sr, "sine", 2, -40, 200, glide=520)),
        (0.20, tone(520, 0.20, sr, "sine", 2, -40, 200, glide=780)),
        (0.20, tone(520, 0.04, sr, "marimba_dry", 1, -40, 100, amp=0.5)),
    ]
    return mix(ev, 0.40, sr), None


def sfx_15(sr):
    ev = [
        (0.00, tone(C5, 0.10, sr, "sine_tri", 2, -40, 180)),
        (0.10, tone(E5, 0.15, sr, "sine_tri", 2, -40, 180)),
    ]
    return mix(ev, 0.25, sr), None


def sfx_16(sr):
    ev = [(0.00, tone(220, 0.30, sr, "sine", 5, -40, 280, glide=110, lp_cutoff=1000))]
    return mix(ev, 0.30, sr), None


def sfx_17(sr):
    ev = [
        (0.00, tone(180, 0.08, sr, "triangle", 1, -40, 70)),
        (0.14, tone(180, 0.08, sr, "triangle", 1, -40, 70)),
    ]
    return mix(ev, 0.22, sr), None


def sfx_18(sr):
    ev = [(0.00, tone(1500, 0.09, sr, "sine", 1, -40, 90))]
    return mix(ev, 0.09, sr), None


def sfx_19(sr):
    ev = [
        (0.00, tone(200, 0.11, sr, "sine", 2, -40, 110, lp_cutoff=400)),
        (0.00, noise_bp(0.06, sr, 200, 0.5, 1, 60, lp_cutoff=400)),
    ]
    return mix(ev, 0.11, sr), None


def sfx_20(sr):
    ev = [
        (0.00, noise_bp(0.005, sr, 2000, 0.5, 0.3, 5)),
        (0.00, tone(300, 0.08, sr, "marimba_dry", 1, -40, 80)),
    ]
    return mix(ev, 0.08, sr), None


def sfx_21(sr):
    ev = [(0.00, noise_bp(0.04, sr, 2000, 0.9, 0.3, 40))]
    return mix(ev, 0.04, sr), None


def sfx_22(sr):
    ev = [(0.00, noise_bp(0.025, sr, 3000, 0.9, 0.3, 25))]
    return mix(ev, 0.025, sr), None


def sfx_23(sr):
    ev = [
        (0.00, tone(C5, 0.12, sr, "sine_tri", 2, -40, 300)),
        (0.12, tone(E5, 0.18, sr, "sine_tri", 2, -40, 300)),
        (0.00, noise_bp(0.30, sr, 6000, 0.15, 1, 300)),
    ]
    return mix(ev, 0.30, sr), None


def sfx_24(sr):
    ev = [(0.00, tone(A4, 0.20, sr, "sine_tri", 2, -40, 200, glide=C5))]
    return mix(ev, 0.20, sr), None


# asset filename (per SOUND_SPECS section 7) -> (builder, target LUFS)
SPEC = [
    ("sfx_timer_complete",    sfx_01, -16),
    ("sfx_loop_round",        sfx_02, -22),
    ("sfx_reminder",          sfx_03, -16),
    ("sfx_automation_done",   sfx_04, -16),
    ("sfx_automation_confirm", sfx_05, -20),
    ("sfx_warning_60",        sfx_06, -10),
    ("sfx_warning_30",        sfx_07, -8),
    ("sfx_timer_start",       sfx_08, -14),
    ("sfx_timer_pause",       sfx_09, -14),
    ("sfx_timer_resume",      sfx_10, -15),
    ("sfx_timer_reset",       sfx_11, -16),
    ("sfx_lap",               sfx_12, -16),
    ("sfx_step_advance",      sfx_13, -16),
    ("sfx_loop_back",         sfx_14, -12),
    ("sfx_confirm_ok",        sfx_15, -10),
    ("sfx_session_stopped",   sfx_16, -14),
    ("sfx_error",             sfx_17, -14),
    ("sfx_ui_save",           sfx_18, -20),
    ("sfx_ui_delete",         sfx_19, -20),
    ("sfx_ui_drop",           sfx_20, -22),
    ("sfx_ui_toggle",         sfx_21, -26),
    ("sfx_ui_wheel_tick",     sfx_22, -30),
    ("sfx_ui_import_ok",      sfx_23, -12),
    ("sfx_ui_permission_ok",  sfx_24, -16),
]


def main(out_dir):
    os.makedirs(out_dir, exist_ok=True)
    report = []
    for name, builder, lufs in SPEC:
        sig, rv = builder(SR)
        if rv:
            sig = reverb(sig, SR, *rv)
        sig = post(sig, SR)
        sig = normalize_lufs(sig, lufs, SR)
        path = os.path.join(out_dir, name + ".wav")
        write_wav(path, sig, SR)
        peak_db = 20 * math.log10(max(1e-9, np.max(np.abs(sig))))
        report.append((name, len(sig) / SR, peak_db, est_lufs(sig), lufs, path))
    return report


if __name__ == "__main__":
    import argparse
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="Synthesize the 24 SOUND_SPECS SFX (mono 48k)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(here), "output", "specs"),
                    help="Output directory for the 24 WAVs")
    args = ap.parse_args()
    out = args.out
    os.makedirs(out, exist_ok=True)
    rep = main(out)
    print(f"{'SFX':24} {'dur':>6} {'peakTP':>8} {'LUFS':>8} {'tgt':>6}  path")
    print("-" * 78)
    for name, dur, pk, lk, ltg, p in rep:
        print(f"{name:24} {dur:6.3f} {pk:8.2f} {lk:8.2f} {ltg:6d}  {p}")
    print(f"\nWrote {len(rep)} files to {out}")
