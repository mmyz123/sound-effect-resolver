#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate a self-contained A/B blind listening page.

Pair two folders of clips (or two explicit lists) and hide their identity
behind randomized "Clip 1 / Clip 2" labels. Votes stay in the browser's
localStorage and can be exported as JSON. No server, no tracker, no network.

  python scripts/blind_test.py --a ./take_a --b ./take_b --out ab.html --seed 7
"""

import argparse
import html
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import html_preview as HP  # noqa: E402 (audio file discovery)

EXTS = HP.AUDIO_EXTS
JS = r"""
<script>
const KEY='sfx_blind_votes';
let votes=JSON.parse(localStorage.getItem(KEY)||'{}');
function vote(id,choice){votes[id]=choice;localStorage.setItem(KEY,JSON.stringify(votes));
  document.querySelectorAll('[data-pair="'+id+'"]').forEach(b=>b.classList.remove('picked'));
  document.querySelector('[data-pair="'+id+'"][data-v="'+choice+'"]').classList.add('picked');}
function exportVotes(){const blob=new Blob([JSON.stringify(votes,null,2)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='blind_votes.json';a.click();}
</script>
"""
CSS = """
body{font:15px system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#222}
.pair{border:1px solid #ddd;border-radius:10px;padding:1rem;margin-bottom:1.2rem}
.col{display:inline-block;width:48%;vertical-align:top}
audio{width:100%}
button{padding:.5rem 1rem;border:1px solid #888;background:#fff;border-radius:6px;cursor:pointer}
button.picked{background:#1d6fe0;color:#fff}
h1{font-size:1.4rem}
"""


def collect(folder):
    if not os.path.isdir(folder):
        return []
    out = []
    for root, _dirs, files in os.walk(folder):
        for f in sorted(files):
            if f.lower().endswith(EXTS):
                out.append(os.path.relpath(os.path.join(root, f), folder))
    return out


def build(a_dir, b_dir, out, seed=0, question="Which sounds better?"):
    a_files, b_files = collect(a_dir), collect(b_dir)
    pairs = list(zip(a_files, b_files)) or [(None, None)]
    rng = random.Random(seed)
    rows = []
    for i, (a, b) in enumerate(pairs):
        # shuffle which unseen label maps to which folder
        swap = rng.random() < 0.5
        left = os.path.join(b_dir, b) if swap else os.path.join(a_dir, a)
        right = os.path.join(a_dir, a) if swap else os.path.join(b_dir, b)
        label_map = {"L": "B" if swap else "A", "R": "A" if swap else "B"}
        rows.append({"id": "p%d" % i, "left": left, "right": right,
                     "map": label_map})
    parts = ["<!doctype html><html><head><meta charset='utf-8'><title>Blind A/B</title>",
             "<style>%s</style></head><body><h1>%s</h1>" %
             (CSS, html.escape(question)),
             "<p>Identity is hidden until you export votes. Pair order is seeded.</p>",
             "<button onclick='exportVotes()'>Export votes JSON</button>"]
    for r in rows:
        parts.append("<div class='pair'><b>Pair %s</b><div class='col'>Clip 1" %
                     html.escape(r["id"]))
        if r["left"]:
            parts.append("<br><audio controls preload='none' src='%s'></audio>" %
                         html.escape(r["left"].replace("\\", "/")))
        parts.append("<br><button data-pair='%s' data-v='L' onclick=\"vote('%s','L')\">Prefer 1</button></div>" %
                     (r["id"], r["id"]))
        parts.append("<div class='col'>Clip 2")
        if r["right"]:
            parts.append("<br><audio controls preload='none' src='%s'></audio>" %
                         html.escape(r["right"].replace("\\", "/")))
        parts.append("<br><button data-pair='%s' data-v='R' onclick=\"vote('%s','R')\">Prefer 2</button></div></div>" %
                     (r["id"], r["id"]))
    parts.append(JS + "</body></html>")
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    # key kept next to the page, not embedded, so the page itself stays blind
    keymap = {r["id"]: r["map"] for r in rows}
    key_path = os.path.splitext(out)[0] + "_key.json"
    with open(key_path, "w", encoding="utf-8") as f:
        json.dump({"seed": seed, "pairs": keymap}, f, indent=2)
    return {"html": os.path.abspath(out), "key": os.path.abspath(key_path),
            "pairs": len(rows), "a": len(a_files), "b": len(b_files),
            "note": "keep the key file private until votes are exported"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--question", default="Which sounds better?")
    a = ap.parse_args(argv)
    print(json.dumps(build(a.a, a.b, a.out, a.seed, a.question),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
