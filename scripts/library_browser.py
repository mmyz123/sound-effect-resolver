"""Offline searchable audition page for the sound library and procedural bank.

Standard CLI: library_browser.py --library INDEX.json --bank BANK.json
              --out browser.html [--extra-dir DIR] [--title TITLE]
Output: JSON on stdout. Single self-contained HTML, no network, deterministic.
"""
import argparse
import hashlib
import html
import json
import os
import urllib.parse

AUDIO_EXT = (".wav", ".ogg", ".mp3", ".flac", ".m4a", ".aif", ".aiff")


def load(library_path=None, bank_path=None, extra_dir=None, out_path=""):
    rows = []
    out_dir = os.path.dirname(os.path.abspath(out_path)) or "."
    if library_path and os.path.isfile(library_path):
        base = os.path.dirname(os.path.abspath(library_path))
        doc = json.load(open(library_path, encoding="utf-8"))
        for e in doc.get("sounds", []):
            p = os.path.normpath(os.path.join(base, e.get("file", "")))
            rel = os.path.relpath(p, out_dir).replace("\\", "/")
            rows.append({
                "id": e["id"], "kind": "library",
                "audio": urllib.parse.quote(rel) if os.path.isfile(p) else "",
                "file": e.get("file", ""), "prompt": e.get("prompt", ""),
                "tags": list(e.get("sceneTags", [])) + list(e.get("keywords", [])),
                "license": e.get("license", "unknown"),
                "source": e.get("source", ""),
                "duration": e.get("duration"), "priority": e.get("priority", 0),
            })
    if bank_path and os.path.isfile(bank_path):
        doc = json.load(open(bank_path, encoding="utf-8"))
        for e in doc.get("entries", []):
            cmd = "procedural_bank.py render-one %s --out <file>.wav" % e["id"]
            rows.append({
                "id": e["id"], "kind": "procedural", "audio": "", "file": "",
                "prompt": e.get("prompt", ""),
                "tags": list(e.get("sceneTags", [])) + list(e.get("keywords", [])),
                "license": e.get("license", "unknown"),
                "source": "recipe:" + str(e.get("recipe", "")),
                "duration": (e.get("duration_ms") or 0) / 1000.0,
                "priority": e.get("priority", 0),
                "params": e.get("params", {}), "command": cmd,
            })
    if extra_dir and os.path.isdir(extra_dir):
        for fn in sorted(os.listdir(extra_dir)):
            if not fn.lower().endswith(AUDIO_EXT):
                continue
            p = os.path.join(extra_dir, fn)
            rel = os.path.relpath(p, out_dir).replace("\\", "/")
            rows.append({
                "id": os.path.splitext(fn)[0], "kind": "external",
                "audio": urllib.parse.quote(rel), "file": fn,
                "prompt": "", "tags": fn.replace("_", " ").split(),
                "license": "unknown", "source": extra_dir,
                "duration": None, "priority": 0,
            })
    rows.sort(key=lambda r: (r["kind"], r["id"]))
    return rows


def build_html(rows, title="Sound library browser"):
    data = json.dumps(rows, ensure_ascii=False, sort_keys=True).replace("<", "\\u003c")
    doc = """<!doctype html>
<meta charset="utf-8">
<title>%(title)s</title>
<style>
body{margin:0;font:14px system-ui,sans-serif;background:#11151c;color:#e8edf5}
header{position:sticky;top:0;background:#18202b;padding:14px 20px;border-bottom:1px solid #2b3646;display:flex;gap:12px;align-items:center;flex-wrap:wrap}
h1{font-size:17px;margin:0 18px 0 0}
input,select{background:#0e131a;color:#e8edf5;border:1px solid #344056;border-radius:6px;padding:7px 10px}
#count{margin-left:auto;color:#91a2b8}
main{padding:12px 20px 40px}
.row{display:grid;grid-template-columns:minmax(180px,1.2fr) minmax(160px,2fr) 130px 90px;gap:12px;align-items:center;padding:10px 8px;border-bottom:1px solid #202b39}
.row:hover{background:#161e29}
.id{font-family:ui-monospace,monospace;color:#8fd0ff;word-break:break-all}
.badge{display:inline-block;font-size:11px;padding:2px 6px;border-radius:4px;background:#25344a;color:#bcd4f0;margin-right:4px}
.badge.procedural{background:#3a2d47;color:#e1c0ff}
.badge.unknown{background:#4a3a25;color:#ffd69b}
.prompt{color:#b9c6d6}
.tags{font-size:11px;color:#7f90a5}
audio{width:100%%;height:30px}
.cmd{font:11px ui-monospace,monospace;color:#93c5a3;word-break:break-all}
button{cursor:pointer;background:#243247;color:#d8e6f7;border:1px solid #3a4b63;border-radius:5px;padding:4px 8px}
</style>
<header><h1>%(title)s</h1>
<input id="q" placeholder="搜索 id / 标签 / 描述" size="34">
<select id="license"><option value="">全部许可</option></select>
<select id="kind"><option value="">全部来源</option><option>library</option><option>procedural</option><option>external</option></select>
<select id="sort"><option value="id">按 id</option><option value="duration">按时长</option></select>
<span id="count"></span></header>
<main id="list"></main>
<script type="application/json" id="data">%(data)s</script>
<script>
const rows=JSON.parse(document.getElementById('data').textContent);
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
for(const k of [...new Set(rows.map(r=>r.license))].sort()) $('#license').insertAdjacentHTML('beforeend',`<option>${esc(k)}</option>`);
function render(){const q=$('#q').value.toLowerCase(),lic=$('#license').value,kind=$('#kind').value;
 let list=rows.filter(r=>(!q||(r.id+' '+r.prompt+' '+r.tags.join(' ')).toLowerCase().includes(q))&&(!lic||r.license===lic)&&(!kind||r.kind===kind));
 if($('#sort').value==='duration') list=list.slice().sort((a,b)=>(a.duration??0)-(b.duration??0));
 $('#count').textContent=list.length+' / '+rows.length;
 $('#list').innerHTML=list.map(r=>`<div class="row">
 <div><div class="id">${esc(r.id)}</div><div class="tags">${r.tags.slice(0,6).map(t=>'<span class="badge">'+esc(t)+'</span>').join('')}</div></div>
 <div><div class="prompt">${esc(r.prompt||r.file||'')}</div>${r.command?`<div class="cmd">${esc(r.command)}</div>`:''}</div>
 <div>${r.audio?`<audio controls preload="none" src="${esc(r.audio)}"></audio>`:'<span class="badge procedural">procedural</span>'}
 <div class="tags">${esc(r.license)} · ${r.duration?r.duration.toFixed(2)+'s':''}</div></div>
 <div><button onclick="navigator.clipboard&&navigator.clipboard.writeText('${esc(r.id).replace(/'/g,"\\'")}')">复制 id</button></div></div>`).join('');}
['#q','#license','#kind','#sort'].forEach(s=>$(s).addEventListener('input',render));render();
</script>
""" % {"title": html.escape(title), "data": data}
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--library")
    ap.add_argument("--bank")
    ap.add_argument("--extra-dir")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="Sound library browser")
    a = ap.parse_args(argv)
    rows = load(a.library, a.bank, a.extra_dir, a.out)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    doc = build_html(rows, a.title)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(doc)
    print(json.dumps({"ok": True, "file": os.path.abspath(a.out),
                      "entries": len(rows),
                      "library": sum(1 for r in rows if r["kind"] == "library"),
                      "procedural": sum(1 for r in rows if r["kind"] == "procedural"),
                      "external": sum(1 for r in rows if r["kind"] == "external"),
                      "bytes": len(doc.encode("utf-8")),
                      "sha256": hashlib.sha256(doc.encode("utf-8")).hexdigest()[:16]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
