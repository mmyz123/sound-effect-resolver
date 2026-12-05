#!/usr/bin/env python3
"""Generate an offline, single-file waveform timeline editor page.

Drag on a waveform to select a region, name it, and export a cue sheet that
compose.py / reaper_export.py can consume. No CDN, no server, no upload: audio
is referenced next to the HTML, waveform peaks are inlined as JSON.
"""
import argparse
import json
import os
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import html_preview as HP  # noqa: E402

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aif", ".aiff")


def _peaks(path, ffmpeg, points=600):
    try:
        return HP._waveform(ffmpeg, path)
    except Exception:
        pass
    try:
        with wave.open(path, "rb") as w:
            sr = w.getframerate()
            n = w.getnframes()
            raw = w.readframes(n)
            import numpy as np
            sig = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
            buckets = min(points, max(1, len(sig)))
            return [float(np.max(np.abs(x))) for x in np.array_split(sig, buckets)]
    except Exception:
        return [0.0] * points


def _tracks(source, ffmpeg):
    if os.path.isdir(source):
        rows = []
        for fn in sorted(os.listdir(source)):
            if fn.lower().endswith(AUDIO_EXT):
                p = os.path.join(source, fn)
                rows.append({"name": os.path.splitext(fn)[0], "file": fn,
                             "peaks": _peaks(p, ffmpeg),
                             "duration_ms": int(os.path.getsize(p) / 48000 * 1000)})
        return rows
    if source.lower().endswith(AUDIO_EXT):
        return [{"name": os.path.splitext(os.path.basename(source))[0],
                 "file": os.path.basename(source), "peaks": _peaks(source, ffmpeg),
                 "duration_ms": int(os.path.getsize(source) / 48000 * 1000)}]
    doc = json.load(open(source, encoding="utf-8"))
    rows = []
    for tr in (doc.get("tracks") or []):
        for it in tr.get("items", []):
            fp = it.get("file", "")
            if not fp or not os.path.exists(fp):
                continue
            rows.append({"name": it.get("name", os.path.basename(fp)), "file": os.path.basename(fp),
                         "peaks": _peaks(fp, ffmpeg),
                         "duration_ms": int(it.get("length_ms", 0)),
                         "start_ms": int(it.get("start_ms", 0))})
    return rows


def build(source, out_path, ffmpeg="ffmpeg"):
    tracks = _tracks(source, ffmpeg)
    if not tracks:
        return {"ok": False, "error": "NO_AUDIO_FOUND", "source": source}
    data = json.dumps(tracks, ensure_ascii=False, separators=(",", ":"))
    html = """<!doctype html>
<meta charset="utf-8"><title>SFX Timeline</title>
<style>
body{background:#11151c;color:#e7ecf3;font:13px/1.5 system-ui,sans-serif;margin:16px}
h1{font-size:17px;margin:0 0 10px} .hint{color:#8b97a8;margin-bottom:14px}
.track{background:#1a212b;border:1px solid #2b3645;border-radius:8px;padding:10px;margin:10px 0}
.name{font-weight:600;margin-bottom:6px} canvas{width:100%;height:74px;display:block;background:#131922;cursor:crosshair}
.row{display:flex;gap:8px;align-items:center;margin-top:8px;flex-wrap:wrap}
input,button{background:#222c3a;color:#e7ecf3;border:1px solid #35425a;border-radius:5px;padding:5px 8px}
button{cursor:pointer} button:hover{border-color:#6289ff}
#cues{width:100%;min-height:130px;background:#0d1117;color:#a9e3b5;font:12px ui-monospace,monospace;border-radius:6px;padding:8px}
.tag{background:#2b3d63;color:#cfe0ff;border-radius:3px;padding:1px 5px;font-size:11px}
</style>
<h1>音效时间线编辑器</h1>
<div class="hint">在波形上按住拖动选择区间 → 填写标签 → 点“添加片段”。导出得到 compose.py 可用的 cues.json。音频文件需与本页面同目录（或保持相对路径）。</div>
<div id="list"></div>
<div class="row"><input id="label" placeholder="片段标签，例如 door_open" size="28">
<button id="add">添加片段</button><button id="export">导出 cues.json</button><button id="clear">清空</button></div>
<textarea id="cues" readonly></textarea>
<script>
const TRACKS=__DATA__;
const cues=[]; const list=document.getElementById('list');
TRACKS.forEach((t,ti)=>{
  const box=document.createElement('div'); box.className='track';
  const nm=document.createElement('div'); nm.className='name'; nm.textContent=t.name+' ';
  const tag=document.createElement('span'); tag.className='tag'; tag.textContent=(t.duration_ms/1000).toFixed(2)+'s'; nm.appendChild(tag);
  const cv=document.createElement('canvas'); box.append(nm,cv); list.appendChild(box);
  let dragging=false,a=0,b=0;
  function draw(sel){
    const r=cv.getBoundingClientRect(), dpr=devicePixelRatio||1;
    cv.width=r.width*dpr; cv.height=74*dpr;
    const x=cv.getContext('2d'); x.scale(dpr,dpr);
    x.fillStyle='#131922'; x.fillRect(0,0,r.width,74);
    const p=t.peaks||[], n=p.length||1;
    x.fillStyle='#5f8cff';
    for(let i=0;i<n;i++){const h=Math.max(1,Math.min(1,p[i])*64), px=i/n*r.width; x.fillRect(px,37-h/2,Math.max(1,r.width/n),h);}
    if(sel){x.fillStyle='rgba(120,220,150,.28)';x.fillRect(a*r.width,0,(b-a)*r.width,74);
      x.fillStyle='#9be6af';x.font='11px monospace';x.fillText(fmt(a*t.duration_ms)+' – '+fmt(b*t.duration_ms),a*r.width+4,13);}
  }
  function fmt(ms){return (ms/1000).toFixed(3)+'s';}
  function pos(e){const r=cv.getBoundingClientRect();return Math.max(0,Math.min(1,(e.clientX-r.left)/r.width));}
  cv.addEventListener('mousedown',e=>{dragging=true;a=pos(e);b=a;draw(true);});
  window.addEventListener('mousemove',e=>{if(dragging){b=pos(e);draw(true);}});
  window.addEventListener('mouseup',()=>{if(dragging){dragging=false;
    const lo=Math.min(a,b),hi=Math.max(a,b);
    if((hi-lo)*t.duration_ms>20){document.getElementById('label').value=document.getElementById('label').value||t.name;
      window.__pending={track:t.name,file:t.file,start_ms:Math.round(lo*t.duration_ms)+(t.start_ms||0),length_ms:Math.round((hi-lo)*t.duration_ms)};}
    draw(false);}});
  draw(false);
});
function render(){document.getElementById('cues').value=JSON.stringify({cues},null,2);}
document.getElementById('add').onclick=()=>{
  const p=window.__pending; if(!p){alert('请先在波形上拖动选择区间');return;}
  cues.push(Object.assign({id:document.getElementById('label').value||'cue_'+cues.length,source:'file',gain_db:0},p));
  document.getElementById('label').value='';window.__pending=null;render();};
document.getElementById('clear').onclick=()=>{cues.length=0;render();};
document.getElementById('export').onclick=()=>{
  const blob=new Blob([JSON.stringify({cues},null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='cues.json';a.click();
  URL.revokeObjectURL(a.href);};
render();
</script>
""".replace("__DATA__", data)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(html)
    return {"ok": True, "page": os.path.abspath(out_path), "tracks": len(tracks),
            "bytes": len(html.encode("utf-8")),
            "hint": "copy referenced audio next to the HTML for playback"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("source", help="audio directory or design JSON")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ffmpeg", default="ffmpeg")
    a = ap.parse_args(argv)
    print(json.dumps(build(a.source, a.out, a.ffmpeg), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.exit(main())
