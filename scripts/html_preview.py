#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audition page: turn a folder of sounds into a playable HTML page.

Shipping a pack means someone (a designer, a client, an agent) has to *listen*.
Sound files alone give no overview; this script builds a self-contained HTML
page with one row per clip — an <audio> player, a real waveform drawn from the
decoded PCM, measured loudness/duration tags, and a quick "quality" badge — so
the whole pack can be auditioned in a browser with zero dependencies.

Usage:
    html_preview.py --dir path/to/pack --out preview.html
    html_preview.py --dir path/to/pack --out preview.html --title "UI Kit"
    html_preview.py --dir a --dir b --out both.html            (merge folders)
    html_preview.py --dir pack --data-waveform pack/waves.json # also export data

The page is fully offline: waveforms are embedded as data (downsampled JSON),
audio files are referenced by relative path, no CDN, no network.

Data export: `--data-waveform file.json` writes per-file {duration, points[],
peaks[], spectrum{bins[]}} so other tools can plot without re-decoding.
"""

import argparse
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

SR_EXPORT = 16000  # decode rate for waveform (fine below ~8kHz content)
POINTS = 600       # waveform buckets

AUDIO_EXTS = (".wav", ".ogg", ".mp3", ".flac", ".aif", ".aiff", ".m4a")


def _waveform(ffmpeg, path):
    """Decode to mono 16k, return (points[], peak) RMS envelope, and raw fft spectrum bins."""
    try:
        proc = subprocess.run(
            [ffmpeg, "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR_EXPORT),
             "-f", "f32le", "-"],
            capture_output=True)
        if proc.returncode != 0:
            return None, None
        raw = proc.stdout
        sig = [float(x) for x in
               struct_unpack_f32(raw)]
    except Exception:
        return None, None
    n = len(sig)
    if n == 0:
        return None, None
    frame = max(1, n // POINTS)
    points = []
    for i in range(0, n, frame):
        chunk = sig[i:i + frame]
        rms = math.sqrt(sum(x * x for x in chunk) / len(chunk))
        points.append(round(min(1.0, rms * 3.0), 4))  # soft headroom for display
    peak = max(abs(x) for x in sig) if sig else 0.0
    return points, round(min(1.0, peak), 5)


def struct_unpack_f32(raw):
    import struct
    n = len(raw) // 4
    return struct.unpack("<%df" % n, raw[:n * 4])


def _spectrum(ffmpeg, path, bins=48):
    """Coarse log-spaced magnitude spectrum (0..~8k) of the loudest window."""
    try:
        proc = subprocess.run(
            [ffmpeg, "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR_EXPORT),
             "-f", "f32le", "-"],
            capture_output=True)
        if proc.returncode != 0:
            return None
        import struct
        raw = proc.stdout
        n = len(raw) // 4
        if n < 1024:
            return None
        sig = list(struct.unpack("<%df" % n, raw[:n * 4]))
    except Exception:
        return None
    size = 2048
    if len(sig) < size:
        size = 1 << (len(sig).bit_length() - 1)
    # loudest window start
    frame = size // 2
    best, best_energy = 0, -1.0
    for s in range(0, max(1, len(sig) - size), frame):
        seg = sig[s:s + size]
        energy = sum(x * x for x in seg) / len(seg)
        if energy > best_energy:
            best_energy, best = energy, s
    seg = sig[best:best + size]
    if len(seg) < size:
        seg += [0.0] * (size - len(seg))
    windowed = [v * (0.5 - 0.5 * math.cos(2 * math.pi * i / (size - 1)))
                for i, v in enumerate(seg)]
    fft = _fft_abs(windowed)
    half = fft[:size // 2]
    total = sum(half) or 1.0
    # log-spaced bin aggregation
    lo_f = 30.0
    out = []
    maxf = SR_EXPORT / 2.0
    for b in range(bins):
        f0 = lo_f * (maxf / lo_f) ** (b / float(bins))
        f1 = lo_f * (maxf / lo_f) ** ((b + 1) / float(bins))
        idx0 = int(f0 / maxf * len(half))
        idx1 = max(idx0 + 1, int(f1 / maxf * len(half)))
        mag = sum(half[idx0:idx1]) / (idx1 - idx0)
        out.append(round(mag / total, 5))
    return out


def _fft_abs(sig):
    """Magnitude spectrum via inspect_audio's radix-2 FFT (power-of-two size)."""
    n = len(sig)
    if n & (n - 1):  # pad to next power of two
        k = 1 << (n - 1).bit_length()
        sig = sig + [0.0] * (k - n)
        n = k
    comp = IA._fft(sig)
    return [abs(v) for v in comp[:len(comp) // 2]]


def _duration_ms(ffmpeg, path):
    try:
        p = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-f", "null", "-"],
                           capture_output=True)
        out = (p.stderr or b"").decode("utf-8", "replace")
        for line in out.splitlines():
            if "Duration:" in line:
                t = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = t.split(":")
                return round((int(h) * 3600 + int(m) * 60 + float(s)) * 1000, 1)
    except Exception:
        pass
    return None


def collect(folders, ffmpeg="ffmpeg"):
    """Return [ {file, rel, name, ext, duration_ms, waveform, peak, spectrum, features} ]."""
    files = []
    for folder in folders:
        folder = os.path.abspath(folder)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            ext = os.path.splitext(name)[1].lower()
            if ext not in AUDIO_EXTS:
                continue
            p = os.path.join(folder, name)
            rel = os.path.relpath(p, os.path.dirname(os.path.abspath(folder)))
            files.append((p, rel, name, ext))
    out = []
    for p, rel, name, ext in files:
        try:
            feats = IA.analyze(p, ffmpeg)
        except Exception:
            feats = {}
        wf, peak = _waveform(ffmpeg, p)
        spec = _spectrum(ffmpeg, p)
        out.append({
            "file": p,
            "rel": rel,
            "name": name,
            "ext": ext,
            "duration_ms": feats.get("duration_ms")
            or _duration_ms(ffmpeg, p),
            "waveform": wf,
            "peak": peak,
            "spectrum": spec,
            "features": feats,
        })
    return out


def build_html(items, title, out_path):
    base = os.path.dirname(os.path.abspath(out_path))
    payload = []
    for it in items:
        f = it["features"]
        src = os.path.relpath(it["file"], base).replace("\\", "/")
        dur = it["duration_ms"]
        payload.append({
            "n": it["name"],
            "src": src,
            "dur": round(dur / 1000.0, 2) if dur else None,
            "lufs": f.get("lufs"),
            "tp": f.get("true_peak_dbtp"),
            "tags": " / ".join(f.get("descriptors") or []),
            "flags": f.get("flags") or [],
            "w": it["waveform"] or [],
            "s": it["spectrum"] or [],
            "p": it["peak"],
        })
    html = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<title>%s</title>
<style>
  body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
       margin:0;background:#14161c;color:#e8eaf0;}
  header{padding:18px 24px;border-bottom:1px solid #2a2e3a;}
  header h1{margin:0;font-size:18px;}
  header p{margin:6px 0 0;color:#9aa0b0;font-size:13px;}
  main{max-width:860px;margin:0 auto;padding:18px 24px 60px;}
  .row{background:#1e222c;border:1px solid #2a2e3a;border-radius:10px;
       margin:12px 0;padding:10px 14px;}
  .title{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
  .name{font-weight:600;font-size:14px;}
  .meta{color:#9aa0b0;font-size:12px;}
  .badge{font-size:11px;padding:1px 8px;border-radius:999px;font-weight:600;}
  .badge.ok{background:#123c28;color:#4ade80;}
  .badge.warn{background:#3c2a12;color:#fbbf24;}
  .badge.flag{background:#3c1220;color:#fb7185;}
  .wave{width:100%%;height:44px;display:block;margin:8px 0 4px;
        background:#14161c;border-radius:6px;}
  audio{width:100%%;height:32px;}
  .count{color:#9aa0b0;font-size:12px;margin-left:8px;}
  .warnline{color:#fbbf24;font-size:11px;margin-top:4px;}
</style>
</head>
<body>
<header>
  <h1>%s <span class="count">%d 个音频</span></h1>
  <p>离线可听 &middot; 波形 = 实测 RMS 包络 &middot; 频谱 = 峰值窗口 FFT</p>
</header>
<main id="list"></main>
<script>
const DATA = %s;
const list = document.getElementById('list');
DATA.forEach(function(it){
  const div = document.createElement('div');
  div.className = 'row';
  let badge = '<span class="badge ok">OK</span>';
  if (it.flags && it.flags.length) {
    badge = '<span class="badge flag">' + it.flags.join(' ') + '</span>';
  }
  const meta = [it.dur ? it.dur + 's' : null,
                it.lufs != null ? it.lufs.toFixed(1) + ' LUFS' : null,
                it.tp != null ? it.tp.toFixed(1) + ' dBTP' : null,
                it.tags || null].filter(Boolean).join(' &middot; ');
  div.innerHTML =
    '<div class="title"><span class="name"></span>' + badge +
    '<span class="meta">' + meta + '</span></div>' +
    '<canvas class="wave" width="640" height="44"></canvas>' +
    '<audio controls preload="none" src="' + it.src + '"></audio>';
  div.querySelector('.name').textContent = it.n;
  const c = div.querySelector('canvas');
  drawWave(c, it.w);
  if (it.s && it.s.length) drawSpec(c, it.s);
  if (it.flags && it.flags.length) {
    const wl = document.createElement('div');
    wl.className = 'warnline';
    wl.textContent = '注意: ' + it.flags.join(' / ');
    div.appendChild(wl);
  }
  list.appendChild(div);
});
function drawWave(c, pts){
  const ctx = c.getContext('2d');
  const W = c.width, H = c.height;
  ctx.fillStyle = '#14161c'; ctx.fillRect(0,0,W,H);
  if (!pts || !pts.length) { ctx.fillStyle='#555'; ctx.fillText('no wave',10,H/2+5); return; }
  const n = pts.length, m = 2;
  ctx.fillStyle = '#5b8def';
  const bw = Math.max(1, (W - m*2) / n);
  for (let i=0;i<n;i++){
    const x = i/(n-1)*(W-m*2)+m;
    const h = Math.max(1, Math.min(H-4, pts[i]*(H-4)));
    ctx.fillRect(x, H/2-h/2, bw, h);
  }
}
function drawSpec(c, spec){
  const ctx = c.getContext('2d');
  ctx.fillStyle = 'rgba(91,141,239,0.14)';
  const W = c.width, H = c.height, n = spec.length;
  for (let i=0;i<n;i++){
    const x = i/(n-1)*W;
    const h = Math.min(H, spec[i]*(H-4));
    ctx.fillRect(x, H-h, Math.max(1, W/n), h);
  }
}
</script>
</body>
</html>""" % (esc(title), title, len(items), json.dumps(payload, ensure_ascii=False))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    return out_path


def esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build an offline HTML audition page for sound packs.")
    ap.add_argument("--dir", action="append", default=[], help="folder with audio (repeatable)")
    ap.add_argument("--out", default="preview.html", help="output html path")
    ap.add_argument("--title", default="Sound Pack Audition", help="page title")
    ap.add_argument("--data-waveform", default=None,
                    help="also write per-file waveform/spectrum JSON for other tools")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)

    if not args.dir:
        print(json.dumps({"error": "no --dir folders"}), file=sys.stderr)
        return 2

    items = collect(args.dir, args.ffmpeg)
    if not items:
        print(json.dumps({"error": "no supported audio files found in %s" % args.dir}),
              file=sys.stderr)
        return 2

    out = build_html(items, args.title, args.out)
    res = {
        "html": os.path.abspath(out),
        "clips": len(items),
        "folders": [os.path.abspath(d) for d in args.dir],
        "files": [it["rel"] for it in items],
    }
    if args.data_waveform:
        data = [{"file": it["rel"], "duration_ms": it["duration_ms"],
                 "peak": it["peak"], "waveform": it["waveform"],
                 "spectrum": it["spectrum"],
                 "features": {k: it["features"].get(k) for k in
                              ("lufs", "true_peak_dbtp", "duration_ms",
                               "spectral_centroid_hz", "flags")}}
                for it in items]
        with open(args.data_waveform, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        res["waveform_data"] = os.path.abspath(args.data_waveform)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())