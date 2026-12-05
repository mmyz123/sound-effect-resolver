#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
multi_timer 音效合成引擎 —— 按 multi_timer_seds.json 设计方案生成 24 个音效。

还原策略（忠于设计方案）：
  ✅ 严格还原：mono/48k、音高序列(pitch)、contour、envelope(attack/sustain/release+T60衰减)、
       duration、loudness_lufs、true_peak_db、timbre 偏音模型（木质/玻璃 4 偏音 inharmonic）、
       槌头噪声(4ms 带通1.3kHz/Q0.8/-18dB)、逐音起点(notes 解析)、房间混响(4音硬编码+notes)、
       滤波(LP/HP/BP 解析)、软削波(tanh)、K-weighting LUFS 归一化+真峰值软限幅。
  ⚠️  近似还原：notes 中"各音独立 T60"(如 240/260/420) 默认用顶层 envelope.decay_ms 统一，
       若 notes 解析到等长 T60 列表则逐音使用；玻璃层/正弦垫叠加在解析到参数时应用。
  ❌ 不处理（非音频）：安卓 res/raw 拷贝、震动、代码节流、App gain——仅生成音频并按方案
       输出 android_raw/ 子目录（含 sfx_warning.ogg 改名），由开发 agent 部署。

输出：
  specs_output/multi_timer/master/      24bit WAV 母带（全部 24 个）
  specs_output/multi_timer/delivery/   交付版：>120ms → OGG q5；≤120ms → 16bit WAV
  specs_output/multi_timer/android_raw/ 6 个通知音（sfx_warning_30 改名 sfx_warning.ogg）
"""
import json, math, os, re, subprocess, wave

import numpy as np

SR = 48000

# 偏音模型：(ratio, level_db, decay_coeff)  —— decay_coeff<1 衰减更快
WOOD  = [(1.0, 0.0, 1.0), (2.01, -9.0, 0.55), (3.02, -16.0, 0.40), (4.18, -23.0, 0.27)]
GLASS = [(1.0, 0.0, 1.0), (2.76, -7.0, 0.72), (5.40, -14.0, 0.45), (8.93, -22.0, 0.30)]

def db2lin(db): return 10.0 ** (db / 20.0)
def t60_to_tau(t60_ms):
    if t60_ms <= 0: return 0.0
    return (t60_ms / 1000.0) / 6.907755278982137   # -60dB = exp(-T60/tau)=0.001

NAME = {'C':0,'C#':1,'D':2,'D#':3,'E':4,'F':5,'F#':6,'G':7,'G#':8,'A':9,'A#':10,'B':11}
def note_to_freq(s):
    s = s.strip()
    m = re.match(r'^([A-G]#?)(-?\d+)$', s)
    if m:
        midi = (int(m.group(2)) + 1) * 12 + NAME[m.group(1)]
        return 440.0 * 2 ** ((midi - 69) / 12.0)
    try: return float(s.replace('Hz', '').strip())
    except: return 440.0

def parse_pitch(pitch):
    """返回频率列表。

    支持 ASCII 箭头 `->` 与文档示例使用的 Unicode 箭头 `→`（含全角空格）。
    之前只认 `->`，导致照 agent-input-spec.md 写 `C5→E5→G5` 的开发 agent
    拿到的不是三音序列，而是 note_to_freq 兜底的 440Hz 单音 —— 静默错误。
    """
    parts = re.split(r'\s*(?:->|→|－>|–>)\s*', (pitch or '').strip())
    return [note_to_freq(p) for p in parts if p]

# ---------- RBJ biquad（手写，无 scipy） ----------
def biquad(sig, sr, ftype, freq, Q=0.707, gain_db=0.0):
    w0 = 2 * math.pi * freq / sr
    cw, sw = math.cos(w0), math.sin(w0)
    if ftype == 'highshelf':
        A = 10 ** (gain_db / 40.0)
        alpha = sw / 2 * math.sqrt((A + 1/A) * (1/Q - 1) + 2)
        b0 = A * ((A+1) + (A-1)*cw + 2*math.sqrt(A)*alpha)
        b1 = -2*A * ((A-1) + (A+1)*cw)
        b2 = A * ((A+1) + (A-1)*cw - 2*math.sqrt(A)*alpha)
        a0 = (A+1) - (A-1)*cw + 2*math.sqrt(A)*alpha
        a1 = 2*((A-1) - (A+1)*cw)
        a2 = (A+1) - (A-1)*cw - 2*math.sqrt(A)*alpha
    elif ftype == 'lowpass':
        alpha = sw / (2*Q)
        b0 = (1-cw)/2; b1 = 1-cw; b2 = (1-cw)/2
        a0 = 1+alpha; a1 = -2*cw; a2 = 1-alpha
    elif ftype == 'highpass':
        alpha = sw / (2*Q)
        b0 = (1+cw)/2; b1 = -(1+cw); b2 = (1+cw)/2
        a0 = 1+alpha; a1 = -2*cw; a2 = 1-alpha
    elif ftype == 'bandpass':
        alpha = sw / (2*Q)
        b0 = Q*alpha; b1 = 0; b2 = -Q*alpha
        a0 = 1+alpha; a1 = -2*cw; a2 = 1-alpha
    else:
        return sig
    b = np.array([b0,b1,b2]) / a0
    a = np.array([1.0,a1/a0,a2/a0])
    return lfilter(b, a, sig)

def lfilter(b, a, x):
    """直接型 II 转置，向量化"""
    n = len(x)
    y = np.zeros(n, dtype=np.float64)
    z1 = z2 = 0.0
    b0,b1,b2 = b; a1,a2 = a[1],a[2]
    for i in range(n):
        y[i] = b0*x[i] + z1
        z1 = b1*x[i] - a1*y[i] + z2
        z2 = b2*x[i] - a2*y[i]
    return y

# ---------- K-weighting LUFS (ITU-R BS.1770-4) ----------
# The old approximation used a generic 38Hz HP (Q=0.5) + 4dB shelf (Q=0.707)
# and a single global RMS. Real BS.1770 uses two FIXED biquad stages plus
# 400ms gated blocks. On shipped clips that approximation read -15.5 LUFS
# where ffmpeg measured -12.5 — a 3dB error, so every "target LUFS" was off.
# Coefficients below are the ITU reference values for 48kHz.
_K1 = (1.53512485958697, -2.69169618940638, 1.19839281085285,
       -1.69065929318241, 0.73248077421585)   # high shelf
_K2 = (1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621)  # RLB high-pass


def _apply_rbj(sig, coefs):
    b0, b1, b2, a1, a2 = coefs
    n = len(sig)
    y = np.zeros(n, dtype=np.float64)
    z1 = z2 = 0.0
    for i in range(n):
        x = sig[i]
        y[i] = b0 * x + z1
        z1 = b1 * x - a1 * y[i] + z2
        z2 = b2 * x - a2 * y[i]
    return y


def k_weight(sig, sr):
    """BS.1770 K-weighting filter (two fixed stages)."""
    if int(sr) != 48000:
        # The ITU coefficients are defined at 48k; for other rates rescale the
        # corner frequencies via the generic RBJ path (best effort).
        s = biquad(sig, sr, 'highpass', 38.0, Q=0.5)
        return biquad(s, sr, 'highshelf', 1681.974450955533, Q=0.7071752369554196,
                      gain_db=3.999843853973347)
    return _apply_rbj(_apply_rbj(sig, _K1), _K2)


def lufs_of(sig, sr):
    """Integrated LUFS with BS.1770 absolute + relative gating."""
    w = k_weight(sig, sr)
    block = max(1, int(round(0.4 * sr)))
    hop = max(1, int(round(0.1 * sr)))
    if len(w) < block:
        # Do NOT zero-pad. A <400ms UI tick padded to a full gate block reads
        # ~5dB low (the silence dilutes the mean). BS.1770 momentary loudness
        # over the actual samples is the correct measure for short clips and
        # matches ffmpeg's K-weighted RMS fallback in audio_post.py.
        energies = [float(np.mean(w ** 2))]
    else:
        energies = []
        for start in range(0, len(w) - block + 1, hop):
            energies.append(float(np.mean(w[start:start + block] ** 2)))
    if not energies:
        return -70.0
    e = np.asarray(energies)
    # Absolute gate at -70 LUFS, then relative gate 10LU below ungated level.
    # (BS.1770 Annex 2)
    abs_gate = 10 ** ((-70.0 + 0.691) / 10.0)
    e = e[e > abs_gate]
    if e.size == 0:
        return -70.0
    ungated = -0.691 + 10 * math.log10(float(np.mean(e)))
    rel_gate = ungated - 10.0
    e = e[e > 10 ** ((rel_gate + 0.691) / 10.0)]
    if e.size == 0:
        return -70.0
    return -0.691 + 10 * math.log10(float(np.mean(e)))
SAFE_TP = -0.3  # 归一化允许的硬上限（dBTP）。低于 0 保证不削波；当规格 true_peak 过紧、
              # 目标 LUFS 在规格上限内无法达到时，放宽峰值到此值以满足响度目标。

def normalize(sig, target, sr, tp_cap):
    """以 LUFS 目标为准的峰值约束归一。

    二分搜索预增益 G，使 tanh 限幅后（峰值≤SAFE_TP）的集成 LUFS == target。
    - 若波形 crest 足够低，在规格 true_peak 上限内即可命中目标 → 维持规格峰值，零回归。
    - 若目标在规格上限内无法达到（如 sfx_error 软削波三角波、sfx_automation_confirm 长拖尾），
      峰值按需放宽至 SAFE_TP（不削波）以满足响度；仍达不到则已是该峰值下最响（方案参数冲突）。
    """
    limiter = db2lin(SAFE_TP)
    pk = float(np.max(np.abs(sig)))
    if pk < 1e-9:
        return sig
    s = sig / pk  # 单位峰值
    lo, hi = 0.0, 1e5
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        cand = np.tanh(s * mid / limiter) * limiter
        if lufs_of(cand, sr) < target:
            lo = mid
        else:
            hi = mid
    return np.tanh(s * hi / limiter) * limiter

# ---------- 房间混响（多回声近似） ----------
def reverb(sig, sr, decay_s, wet):
    if decay_s <= 0 or wet <= 0: return sig
    out = np.zeros_like(sig)
    for d_ms in (29, 37, 53, 71, 97, 113):
        n = max(1, int(d_ms/1000*sr))
        g = 0.62
        total = np.zeros_like(sig)
        cur = sig.copy()
        K = min(int(decay_s/(n/sr)) + 1, 40)
        for k in range(K):
            total += (g**k) * np.roll(cur, k*n)
            cur = (g**k) * np.roll(cur, n)
        out += total
    out /= 6.0
    return (1-wet)*sig + wet*out

# ---------- 槌头噪声 ----------
def mallet_noise(sr, amp_db=-18.0, dur_ms=4.0):
    n = max(1, int(dur_ms/1000*sr))
    rng = np.random.default_rng(1234)
    noise = rng.standard_normal(n)
    noise = biquad(noise, sr, 'bandpass', 1300.0, Q=0.8)
    env = np.ones(n)
    if n > 1: env = np.linspace(1.0, 0.0, n) ** 2
    noise = noise * env * db2lin(amp_db)
    return noise

# ---------- notes 解析 ----------
def parse_notes(notes):
    if not notes: return {}
    t = notes.replace('−', '-')
    info = {}
    m = re.search(r'起点\s*([\d.,\s/]+?)ms', t)
    if m:
        vals = re.findall(r'\d+\.?\d*', m.group(1))
        info['onsets'] = [float(v) for v in vals]
    ts = re.findall(r'T60\s*(\d+)\s*ms', t)
    if ts: info['t60_list'] = [float(v) for v in ts]
    m = re.search(r'(?:房间|板)混响\s*([\d.]+)s\s*/\s*(\d+)%', t)
    if m: info['reverb'] = (float(m.group(1)), float(m.group(2))/100.0)
    m = re.search(r'叠玻璃层\s*(\d+)\s*ms[（(]\s*-?\s*(\d+)\s*dB', t)
    if m: info['glass'] = (float(m.group(1)), float(m.group(2)))
    m = re.search(r'正弦垫[（(]\s*-?\s*(\d+)\s*dB', t)
    if m: info['pad_db'] = float(m.group(1))
    # 滤波（仅匹配时赋值，避免写 None）
    m = re.search(r'(?:LP|低通)\s*(\d+)\s*kHz', t)
    if m: info['lp'] = float(m.group(1))*1000
    m = re.search(r'低通\s*(\d+)\s*Hz', t)
    if m: info['lp'] = float(m.group(1))
    m = re.search(r'(?:高通|HP)\s*(\d+)\s*Hz', t)
    if m: info['hp'] = float(m.group(1))
    m = re.search(r'带通\s*(\d+)[-–]\s*(\d+)\s*Hz', t)
    if m: info['bp'] = (float(m.group(1)), float(m.group(2)))
    m = re.search(r'带通\s*(\d+)\s*kHz', t)
    if m: info['bp_c'] = float(m.group(1))*1000
    # 第二音抬亮 (warning_30) / 第二击降音分 等用默认
    return info

# ---------- 单音包络 ----------
def amp_env(n, sr, attack_ms, sustain_ms, release_ms):
    env = np.ones(n)
    a = int(attack_ms/1000*sr); s = int(sustain_ms/1000*sr); r = int(release_ms/1000*sr)
    if a > 0: env[:a] = np.linspace(0,1,a)
    if r > 0 and r < n:
        env[max(0,n-r):n] *= np.linspace(1,0,r)
    return env, a, s

# ---------- 偏音打击音（marimba/wood/bell） ----------
def synth_struck(freqs, partials, env, sr, onsets, dur_ms, notes_info, timbre):
    n = int(dur_ms/1000*sr)
    sig = np.zeros(n)
    decay_ms = env['decay_ms']
    t60_list = notes_info.get('t60_list')
    use_per_tone_t60 = (t60_list and len(t60_list) == len(freqs))
    for idx, f0 in enumerate(freqs):
        t60 = t60_list[idx] if use_per_tone_t60 else decay_ms
        tone_len = n - int(onsets[idx]/1000*sr)
        if tone_len <= 0: continue
        env_t, a, s = amp_env(tone_len, sr, env['attack_ms'], env['sustain_ms'], env['release_ms'])
        out = np.zeros(tone_len)
        for (ratio, lvl, coeff) in partials:
            tau = t60_to_tau(t60) / coeff
            t = np.arange(tone_len)/sr
            osc = np.sin(2*np.pi*f0*ratio*t)
            if tau > 0:
                decay = np.exp(-np.maximum(0, t - s/sr)/tau)
            else:
                decay = np.ones(tone_len)
            out += osc * decay * db2lin(lvl)
        out *= env_t
        # 末音叠玻璃层
        if idx == len(freqs)-1 and 'glass' in notes_info:
            g_dur, g_db = notes_info['glass']
            g_len = min(tone_len, int(g_dur/1000*sr))
            g_t = np.arange(g_len)/sr
            g = np.zeros(tone_len)
            for (ratio, lvl, coeff) in GLASS:
                tau = t60_to_tau(g_dur)/coeff
                g[:g_len] += np.sin(2*np.pi*f0*ratio*g_t)*np.exp(-g_t/tau)*db2lin(lvl)
            out += g * db2lin(g_db)
        sig[int(onsets[idx]/1000*sr):] += out
    # 槌头噪声（木质/木琴事件音）
    if timbre in ('marimba','wood') and dur_ms > 60:
        mn = mallet_noise(sr)
        L = min(len(mn), n)
        sig[:L] += mn[:L]
    return sig

# ---------- 振荡器滑音（sine/triangle） ----------
def synth_osc(freqs, wave, env, sr, onsets, dur_ms, notes_info):
    n = int(dur_ms/1000*sr)
    sig = np.zeros(n)
    for idx, f0 in enumerate(freqs):
        on = int(onsets[idx]/1000*sr)
        tone_len = n - on
        if tone_len <= 0: continue
        env_t, a, s = amp_env(tone_len, sr, env['attack_ms'], env['sustain_ms'], env['release_ms'])
        t = np.arange(tone_len)/sr
        # 频率包络（单音则恒定；多音用线性 glide 到下一音）
        if len(freqs) > 1 and idx < len(freqs)-1:
            f1 = freqs[idx+1]
            fr = np.linspace(f0, f1, tone_len)
        else:
            fr = np.full(tone_len, f0)
        phase = 2*np.pi*np.cumsum(fr)/sr
        if wave == 'triangle':
            osc = 2*np.abs(((phase/(2*np.pi)) % 1) - 0.5) - 1.0
        else:
            osc = np.sin(phase)
        tau = t60_to_tau(env['decay_ms'])
        decay = np.exp(-np.maximum(0, t - s/sr)/tau) if tau>0 else np.ones(tone_len)
        out = osc * decay * env_t
        if wave == 'triangle':
            out = np.tanh(out*1.5)/1.5  # 软削波 drive 1.5
        sig[on:] += out
    return sig

# ---------- 噪声/带通（bandpass/noise） ----------
def synth_noise(sfx, env, sr, onsets, dur_ms, notes_info):
    n = int(dur_ms/1000*sr)
    sig = np.zeros(n)
    rng = np.random.default_rng(42)
    noise = rng.standard_normal(n)
    # 主滤波
    if 'bp' in notes_info:
        lo, hi = notes_info['bp']
        noise = biquad(noise, sr, 'bandpass', math.sqrt(lo*hi), Q=hi/(hi-lo))
    elif 'bp_c' in notes_info:
        f = notes_info['bp_c']
        noise = biquad(noise, sr, 'bandpass', f, Q=2.0)
    # 叠正弦层（解析 "XkHz 正弦"）
    m = re.search(r'(\d+(?:\.\d+)?)\s*kHz\s*正弦', sfx.get('notes','').replace('−','-'))
    if m:
        f = float(m.group(1))*1000
        t = np.arange(n)/sr
        sig_sine = np.sin(2*np.pi*f*t)*db2lin(-10)
        env_t,_,_ = amp_env(n, sr, env['attack_ms'], env['sustain_ms'], env['release_ms'])
        sig_sine *= env_t
        sig += sig_sine
    env_t,_,_ = amp_env(n, sr, env['attack_ms'], env['sustain_ms'], env['release_ms'])
    tau = t60_to_tau(env['decay_ms'])
    if tau>0:
        decay = np.exp(-np.arange(n)/sr/tau)
        noise *= decay
    sig += noise * env_t
    return sig

# ---------- 主合成 ----------
REVERB_FIXED = {
    'sfx_timer_complete': (0.35, 0.12),
    'sfx_reminder': (0.55, 0.20),
    'sfx_automation_done': (0.5, 0.18),
    'sfx_automation_confirm': (0.3, 0.10),
}

def synth_one(sfx, sr=SR):
    # Fill schema-optional fields so a partial SEDS entry still renders.
    dur = sfx.get('duration_ms', 200)
    env = sfx.get('envelope') or {}
    env = {
        'attack_ms': env.get('attack_ms', 3),
        'decay_ms': env.get('decay_ms', min(dur * 0.6, 200)),
        'sustain_ms': env.get('sustain_ms', 0),
        'release_ms': env.get('release_ms', min(dur * 0.2, 60)),
    }
    if not sfx.get('pitch'):
        raise ValueError("missing 'pitch'")
    notes_info = parse_notes(sfx.get('notes', ''))
    freqs = parse_pitch(sfx['pitch'])
    # 默认等间距起点
    default_spacing = min(110.0, max(40.0, (dur - 150)/max(1, len(freqs)-1))) if len(freqs) > 1 else 0.0
    onsets = notes_info.get('onsets')
    if not onsets or len(onsets) != len(freqs):
        onsets = [i*default_spacing for i in range(len(freqs))]
    timbre = sfx.get('timbre', 'sine')
    if timbre in ('marimba', 'wood', 'bell'):
        partials = WOOD if timbre in ('marimba', 'wood') else GLASS
        sig = synth_struck(freqs, partials, env, sr, onsets, dur, notes_info, timbre)
    elif timbre in ('sine', 'triangle'):
        sig = synth_osc(freqs, timbre, env, sr, onsets, dur, notes_info)
    elif timbre in ('noise', 'bandpass'):
        sig = synth_noise(sfx, env, sr, onsets, dur, notes_info)
    else:
        sig = synth_osc(freqs, 'sine', env, sr, onsets, dur, notes_info)
    # 滤波
    if notes_info.get('lp'): sig = biquad(sig, sr, 'lowpass', notes_info['lp'], Q=0.707)
    if notes_info.get('hp'): sig = biquad(sig, sr, 'highpass', notes_info['hp'], Q=0.707)
    # 混响（硬编码 4 音，或 notes 解析到）
    rev = REVERB_FIXED.get(sfx.get('id')) or notes_info.get('reverb')
    if rev: sig = reverb(sig, sr, rev[0], rev[1])
    # 归一化
    tp = sfx.get('true_peak_db', -1.5)
    sig = normalize(sig, sfx.get('loudness_lufs', -20.0), sr, tp)
    return sig

# ---------- 输出 ----------
def write_wav(path, sig, sr, bits=24):
    sig = np.clip(sig, -1.0, 1.0)
    w = wave.open(path, 'wb')
    w.setnchannels(1); w.setsampwidth(bits//8); w.setframerate(sr)
    if bits == 24:
        data = (sig * 8388607.0).astype('<i4')
        ba = np.frombuffer(data.tobytes(), dtype=np.uint8).reshape(-1,4)
        w.writeframes(ba[:, :3].tobytes())
    else:
        w.writeframes((sig*32767).astype('<i2').tobytes())
    w.close()

def main(argv=None):
    import argparse
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap = argparse.ArgumentParser(description="Synthesize multi_timer SFX from a SEDS JSON")
    ap.add_argument('--seds', default=os.path.join(base, 'designs', 'multi_timer_seds.json'),
                    help='Path to a SEDS JSON with a top-level "sfx" array')
    ap.add_argument('--out', default=os.path.join(base, 'output', 'multi_timer'),
                    help='Output root (will contain master/ delivery/ android_raw/)')
    args = ap.parse_args(argv)
    with open(args.seds, encoding='utf-8') as f:
        doc = json.load(f)
    out_root = args.out
    master = os.path.join(out_root, 'master'); delivery = os.path.join(out_root, 'delivery')
    android = os.path.join(out_root, 'android_raw')
    for d in (master, delivery, android): os.makedirs(d, exist_ok=True)
    ffmpeg = 'ffmpeg'
    rows = []
    for sfx in doc['sfx']:
        sig = synth_one(sfx, SR)
        tp = sfx.get('true_peak_db', -1.5)
        measured_tp = 20*math.log10(np.max(np.abs(sig)) + 1e-12)
        measured_lufs = lufs_of(sig, SR)
        fn = sfx['id']
        # 母带 24bit
        write_wav(os.path.join(master, fn + '.wav'), sig, SR, bits=24)
        # 交付版
        if sfx['duration_ms'] > 120:
            wv = os.path.join(delivery, fn + '.wav')
            write_wav(wv, sig, SR, bits=24)
            try:
                og = os.path.join(delivery, fn + '.ogg')
                subprocess.run([ffmpeg,'-y','-i',wv,'-c:a','libvorbis','-q:a','5',og],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
                os.remove(wv)
            except Exception as e:
                rows.append((fn, sfx['duration_ms'], sfx['loudness_lufs'], round(measured_lufs,2), round(measured_tp,2), 'OGG失败:'+str(e)))
        else:
            write_wav(os.path.join(delivery, fn + '.wav'), sig, SR, bits=16)
        rows.append((fn, sfx['duration_ms'], sfx['loudness_lufs'], round(measured_lufs,2), round(measured_tp,2), 'OK' if measured_tp<=tp+0.5 else 'TP超限'))
    # android_raw: 6 个通知音（推断集合）
    notify = ['sfx_timer_complete','sfx_reminder','sfx_warning_60','sfx_warning_30','sfx_loop_round','sfx_automation_done']
    for fn in notify:
        src = os.path.join(delivery, fn + ('.ogg' if os.path.exists(os.path.join(delivery, fn+'.ogg')) else '.wav'))
        if fn == 'sfx_warning_30':
            dst = os.path.join(android, 'sfx_warning.ogg' if src.endswith('.ogg') else 'sfx_warning.wav')
        else:
            dst = os.path.join(android, os.path.basename(src))
        if os.path.exists(src):
            import shutil; shutil.copy(src, dst)
    # 报告
    print(f"{'id':24} {'dur':>5} {'tgtLUFS':>8} {'measLUFS':>9} {'measTP':>7}  flag")
    print('-'*70)
    for r in rows:
        print(f"{r[0]:24} {r[1]:>5} {r[2]:>8} {r[3]:>9} {r[4]:>7}  {r[5]}")

if __name__ == '__main__':
    main()
