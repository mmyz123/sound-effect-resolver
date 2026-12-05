#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sound_expansion 合成引擎 —— 按 SOUND_EXPANSION_DESIGN.md / sound_expansion_seds.json
生成 12 个新增音效。复用 synth_multitimer 的偏音模型与 DSP，新增三条硬约束：

  ✅ 严格峰值约束：每条按自身 true_peak_db 限幅（不放宽到 SAFE_TP），
     二分搜索使 tanh 限幅后 K-weighting LUFS 命中目标；达不到则如实标记。
  ✅ DC 阻断：一阶高通去 DC，满足 DC < 0.1% FS。
  ✅ 尾部静音：最后 5ms 平方淡出到 0，满足尾音 <= -50 dBFS 防 click。
  ✅ 容器：<=120ms → WAV PCM16；>120ms → OGG Vorbis q5。

合成种类：
  glide   单音滑音（sine/triangle），频率 f0->f1 在前 70% 时长完成
  struck  木质序列音（WOOD 4 偏音 + 槌头噪声），onsets_ms 逐音起点
  bell    玻璃序列音（GLASS 4 偏音），onsets_ms 逐音起点
  airflow 带通气流噪声，中心频率随 f0->f1 crossfade 滑动 + 弱正弦定向

输出：specs_output/sound_expansion/{master,delivery}/
"""
import json, math, os, subprocess, sys
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import synth_multitimer as mt

SR = mt.SR
db2lin = mt.db2lin
t60_to_tau = mt.t60_to_tau
biquad = mt.biquad
k_weight = mt.k_weight
lufs_of = mt.lufs_of
amp_env = mt.amp_env
parse_pitch = mt.parse_pitch
synth_struck = mt.synth_struck
write_wav = mt.write_wav
WOOD, GLASS = mt.WOOD, mt.GLASS


# ---------- 严格峰值归一（每条用自己的 true_peak，不放宽） ----------
def normalize_strict(sig, target, sr, tp_cap):
    cap = db2lin(tp_cap)
    pk = float(np.max(np.abs(sig)))
    if pk < 1e-9:
        return sig, False
    s = sig / pk
    lo, hi = 0.0, 1e5
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        cand = np.tanh(s * mid / cap) * cap
        if lufs_of(cand, sr) < target:
            lo = mid
        else:
            hi = mid
    out = np.tanh(s * hi / cap) * cap
    ok = abs(lufs_of(out, sr) - target) <= 1.5
    return out, ok


# ---------- DC 阻断（一阶高通） ----------
def dc_block(sig, R=0.997):
    out = np.zeros_like(sig)
    px = py = 0.0
    for i in range(len(sig)):
        x = sig[i]
        py = x - px + R * py
        out[i] = py
        px = x
    return out


# ---------- 尾部 5ms 静音 ----------
def tail_silence(sig, sr, tail_ms=5.0, floor_db=-55.0):
    """最后 5ms 全程压到 floor_db(-55dBFS) 以下（满足 < -50dBFS）。
    为此在最后 5ms 之前留 12ms 过渡段，用余弦平方从 1 平滑降到 floor，
    保证过渡段末尾与静音段无幅度跳变（防 click）。"""
    n5 = int(tail_ms / 1000 * sr)
    L = len(sig)
    if n5 <= 0 or n5 >= L:
        return sig
    floor = 10 ** (floor_db / 20.0)
    trans = min(int(12 / 1000 * sr), L - n5)
    fade_start = L - n5 - trans
    out = sig.copy()
    x = np.linspace(0.0, 1.0, trans)
    w = floor + (1 - floor) * np.cos(np.pi / 2 * x) ** 2
    out[fade_start:fade_start + trans] = sig[fade_start:fade_start + trans] * w
    out[L - n5:] = sig[L - n5:] * floor
    return out


# ---------- 单音滑音 ----------
def synth_glide(freqs, wave, env, sr, dur_ms, glide_frac=0.70):
    n = int(dur_ms / 1000 * sr)
    f0 = freqs[0]
    f1 = freqs[-1] if len(freqs) > 1 else f0
    t = np.arange(n) / sr
    gt = max(1, int(dur_ms * glide_frac / 1000 * sr))
    fr = np.full(n, f1)
    fr[:gt] = np.linspace(f0, f1, gt)
    phase = 2 * np.pi * np.cumsum(fr) / sr
    if wave == 'triangle':
        osc = 2 * np.abs(((phase / (2 * np.pi)) % 1) - 0.5) - 1.0
    else:
        osc = np.sin(phase)
    env_t, _, s = amp_env(n, sr, env['attack_ms'], env['sustain_ms'], env['release_ms'])
    tau = t60_to_tau(env['decay_ms'])
    decay = np.exp(-np.maximum(0, t - s / sr) / tau) if tau > 0 else np.ones(n)
    return osc * decay * env_t


# ---------- 带通气流噪声（中心频率滑动） ----------
def synth_airflow(freqs, env, sr, dur_ms):
    n = int(dur_ms / 1000 * sr)
    rng = np.random.default_rng(77)
    noise = rng.standard_normal(n)
    f0 = freqs[0]
    f1 = freqs[-1] if len(freqs) > 1 else f0
    # 两路带通 crossfade 模拟中心频率 f0->f1
    b0 = biquad(noise, sr, 'bandpass', f0, Q=1.2)
    b1 = biquad(noise, sr, 'bandpass', f1, Q=1.2)
    cross = np.linspace(0.0, 1.0, n)
    bp = b0 * (1 - cross) + b1 * cross
    # 弱正弦层给方向感
    t = np.arange(n) / sr
    gt = max(1, int(dur_ms * 0.70 / 1000 * sr))
    fr = np.full(n, f1)
    fr[:gt] = np.linspace(f0, f1, gt)
    tone = np.sin(2 * np.pi * np.cumsum(fr) / sr) * db2lin(-12)
    sig = bp + tone
    env_t, _, s = amp_env(n, sr, env['attack_ms'], env['sustain_ms'], env['release_ms'])
    tau = t60_to_tau(env['decay_ms'])
    decay = np.exp(-np.maximum(0, t - s / sr) / tau) if tau > 0 else np.ones(n)
    return sig * decay * env_t


# ---------- 单条合成 ----------
def build_one(cfg, sr=SR):
    # Fill schema-optional fields so a partial SEDS entry still renders instead
    # of raising KeyError. Defaults mirror the console defaults in seds.schema.json.
    dur = cfg.get('duration_ms', 200)
    env = cfg.get('envelope') or {}
    env = {
        'attack_ms': env.get('attack_ms', 3),
        'decay_ms': env.get('decay_ms', min(dur * 0.6, 200)),
        'sustain_ms': env.get('sustain_ms', 0),
        'release_ms': env.get('release_ms', min(dur * 0.2, 60)),
    }
    if not cfg.get('pitch'):
        raise ValueError("missing 'pitch'")
    freqs = parse_pitch(cfg['pitch'])
    kind = cfg.get('kind', 'glide')
    if kind == 'glide':
        sig = synth_glide(freqs, cfg.get('wave', 'sine'), env, sr, dur)
        notes_info = {}
    elif kind == 'airflow':
        sig = synth_airflow(freqs, env, sr, dur)
        notes_info = {}
    elif kind in ('struck', 'bell'):
        partials = WOOD if kind == 'struck' else GLASS
        onsets = cfg.get('onsets_ms') or [i * 110.0 for i in range(len(freqs))]
        notes_info = {}
        if cfg.get('t60_list'):
            notes_info['t60_list'] = cfg['t60_list']
        timbre = 'marimba' if cfg.get('wave') == 'marimba' else ('wood' if kind == 'struck' else 'bell')
        sig = synth_struck(freqs, partials, env, sr, onsets, dur, notes_info, timbre)
    else:
        sig = synth_glide(freqs, 'sine', env, sr, dur)
        notes_info = {}
    target_lufs = cfg.get('loudness_lufs', -20.0)
    tp_cap = cfg.get('true_peak_db', -1.5)
    # DC 阻断 -> 严格峰值归一 -> 再 DC 阻断 -> 尾部静音 -> 精确去直流
    sig = dc_block(sig)
    sig, ok = normalize_strict(sig, target_lufs, sr, tp_cap)
    sig = dc_block(sig)
    sig = tail_silence(sig, sr, 5.0)
    sig = sig - np.mean(sig)  # 精确去直流：一阶高通对 <50ms 短音收敛不足，补一步
    return sig, ok


# ---------- 指标 ----------
def metrics(sig, sr):
    lufs = lufs_of(sig, sr)
    tp = 20 * math.log10(float(np.max(np.abs(sig))) + 1e-12)
    dc_pct = abs(float(np.mean(sig))) * 100.0
    n5 = int(5 / 1000 * sr)
    tail_db = 20 * math.log10(float(np.max(np.abs(sig[-n5:]))) + 1e-12) if n5 < len(sig) else -999
    return lufs, tp, dc_pct, tail_db


def main(argv=None):
    import argparse
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Synthesize expansion SFX from a SEDS JSON (strict peak/DC/tail)")
    ap.add_argument('--seds', default=os.path.join(base, 'designs', 'sound_expansion_seds.json'),
                    help='Path to a SEDS JSON with a top-level "sfx" array')
    ap.add_argument('--out', default=os.path.join(base, 'output', 'sound_expansion'),
                    help='Output root (will contain master/ delivery/)')
    args = ap.parse_args(argv)
    with open(args.seds, encoding='utf-8') as f:
        doc = json.load(f)
    out_root = args.out
    master = os.path.join(out_root, 'master')
    delivery = os.path.join(out_root, 'delivery')
    for d in (master, delivery):
        os.makedirs(d, exist_ok=True)
    ffmpeg = 'ffmpeg'
    rows = []
    for cfg in doc['sfx']:
        sig, ok = build_one(cfg, SR)
        lufs, tp, dc_pct, tail_db = metrics(sig, SR)
        fn = cfg['id']
        # 母带 24bit
        write_wav(os.path.join(master, fn + '.wav'), sig, SR, bits=24)
        # 交付版容器
        if cfg['duration_ms'] > 120:
            wv = os.path.join(delivery, fn + '.wav')
            write_wav(wv, sig, SR, bits=24)
            try:
                og = os.path.join(delivery, fn + '.ogg')
                subprocess.run([ffmpeg, '-y', '-i', wv, '-c:a', 'libvorbis', '-q:a', '5', og],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                os.remove(wv)
                container = 'OGG'
            except Exception as e:
                container = 'OGG-FAIL'
        else:
            write_wav(os.path.join(delivery, fn + '.wav'), sig, SR, bits=16)
            container = 'WAV16'
        flags = []
        if not ok: flags.append('LUFS差')
        if tp > cfg['true_peak_db'] + 0.3: flags.append('TP超限')
        if dc_pct >= 0.1: flags.append('DC超限')
        if tail_db > -50: flags.append('尾音超限')
        rows.append((fn, cfg['duration_ms'], cfg['loudness_lufs'], round(lufs, 2), round(tp, 2),
                     round(dc_pct, 4), round(tail_db, 1), container, 'OK' if not flags else '/'.join(flags)))
    print(f"{'id':22} {'dur':>4} {'tgtL':>6} {'measL':>7} {'TP':>6} {'DC%':>7} {'tail':>6} {'fmt':>6}  flag")
    print('-' * 88)
    for r in rows:
        print(f"{r[0]:22} {r[1]:>4} {r[2]:>6} {r[3]:>7} {r[4]:>6} {r[5]:>7} {r[6]:>6} {r[7]:>6}  {r[8]}")


if __name__ == '__main__':
    main()
