#!/usr/bin/env python3
"""Turn a plain-language script or scene description into a foley cue design."""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import procedural_bank as PB  # noqa: E402

# (keywords, bank prompt, gain_db, length_ms, category)
RULES = [
    (("脚步", "走路", "走", "快步", "迈步", "奔跑", "跑动", "footstep",
      "footsteps", "walking", "running"),
     "footsteps on hard floor", -2, 700, "body"),
    (("敲门", "敲打", "敲击", "knock", "knocking"), "knock on wooden door", -1, 400, "contact"),
    (("开门", "关门", "门轴", "door", "gate"), "door hinge creak and close", -3, 900, "contact"),
    (("雨", "下雨", "雨滴", "rain", "drizzle"), "rain on metal roof", -10, 3000, "ambience"),
    (("风", "刮风", "wind", "breeze"), "wind howling ambience", -12, 3000, "ambience"),
    (("雷", "打雷", "thunder"), "distant thunder rumble", -4, 2500, "ambience"),
    (("海", "浪", "海边", "ocean", "waves"), "ocean waves ambience", -11, 3000, "ambience"),
    (("玻璃", "碎", "破碎", "glass", "shatter"), "glass shatter impact", -2, 900, "impact"),
    (("金属", "铁", "撞击", "撞", "metal", "clang", "impact"),
     "metal impact clang", -2, 700, "impact"),
    (("纸", "翻页", "paper", "page turn"), "paper rustle page turn", -8, 500, "material"),
    (("键盘", "打字", "keyboard", "typing"), "keyboard typing clicks", -8, 1000, "ui"),
    (("按钮", "点击", "确认", "click", "button", "tap"), "ui click confirm", -6, 250, "ui"),
    (("爆炸", "炸开", "explosion", "blast", "bomb"), "explosion impact", -1, 2000, "impact"),
    (("枪", "射击", "gunshot", "gun", "shot"), "gunshot crack", -1, 500, "impact"),
    (("刀", "剑", "拔剑", "blade", "sword", "knife"), "metal blade swish", -5, 600, "motion"),
    (("布料", "衣服", "衣角", "fabric", "cloth"), "cloth rustle fabric move", -9, 600, "material"),
    (("拉链", "zipper"), "zipper pull", -7, 500, "material"),
    (("时钟", "钟表", "滴答", "clock", "tick", "tock"), "clock tick tock", -10, 1000, "ambience"),
    (("电话", "来电", "phone", "ring"), "phone ring tone", -7, 2000, "ui"),
    (("车", "引擎", "发动机", "engine", "car", "traffic"), "car engine traffic ambience", -12, 3000, "ambience"),
    (("鸟", "虫", "夜晚", "bird", "insect", "cricket", "night"),
     "night insects crickets ambience", -14, 3000, "ambience"),
    (("嗖", "飞过", "掠过", "whoosh", "flyby", "swish"), "whoosh flyby swoosh", -4, 800, "motion"),
    (("咚", "轰", "砰", "boom", "bang", "thud"), "deep impact thud boom", -2, 900, "impact"),
    (("哗啦", "水", "倒水", "湿", "water", "splash", "pour"), "water splash pour", -5, 900, "material"),
]
SPLIT = re.compile(r"[。！？!?；;\n]+|[.]{2,}")
CJK = re.compile(r"[\u4e00-\u9fff]")


def _split(text):
    lines = []
    for chunk in SPLIT.split(text):
        s = chunk.strip()
        if s:
            lines.append(s)
    return lines


def _seconds(line, pace_cjk, pace_en):
    cjk = len(CJK.findall(line))
    words = len(re.findall(r"[A-Za-z0-9']+", line))
    return cjk / pace_cjk + words / pace_en


def scan(text, pace_cjk=5.0, pace_en=2.8, gap_ms=350, offset_ms=0,
         length_ms=None, gain_db=0.0, source="bank", limit_per_line=2):
    lines = _split(text)
    storyboard, cues, unmatched = [], [], []
    cursor_ms = 0
    for n, line in enumerate(lines, 1):
        dur_ms = int(round(_seconds(line, pace_cjk, pace_en) * 1000))
        row = {"line": n, "text": line, "at_ms": cursor_ms,
               "until_ms": cursor_ms + dur_ms, "cues": []}
        hits = []
        lowered = line.lower()
        for keywords, prompt, db, length, category in RULES:
            matched = [k for k in keywords if k in lowered]
            if matched:
                hits.append((len(matched[0]), matched[0], prompt, db,
                             length_ms or length, category))
        order = {r[1]: i for i, r in enumerate(RULES)}
        hits.sort(key=lambda h: (-h[0], order.get(h[2], 999)))
        for _weight, keyword, prompt, db, length, category in hits[:limit_per_line]:
            cue = {"source": source if source != "bank" else "bank",
                   "value": prompt if source == "bank" else line,
                   "at_ms": cursor_ms + offset_ms, "length_ms": length,
                   "gain_db": round(db + gain_db, 2),
                   "category": category, "matched": keyword, "line": n}
            cues.append(cue)
            row["cues"].append(cue)
        if not hits:
            unmatched.append({"line": n, "text": line})
        storyboard.append(row)
        cursor_ms += dur_ms + gap_ms
    design = {"schema": "sfx.compose.v1", "sr": 48000, "bits": 24, "cues": cues}
    return {"ok": True, "lines": len(lines), "cues": len(cues),
            "duration_ms": max(0, cursor_ms - gap_ms),
            "unmatched": unmatched, "storyboard": storyboard,
            "design": design}


def validate_cues(design, ffmpeg="ffmpeg"):
    bank = PB.load_bank()
    rows = []
    for cue in design.get("cues", []):
        hit, score = PB.best_match(cue.get("value", ""), commercial=False, threshold=0.0)
        rows.append({"value": cue.get("value"), "bank_match": hit["id"] if hit else None,
                     "score": round(float(score), 4)})
    return {"ok": all(r["bank_match"] for r in rows), "matches": rows}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("text", nargs="?", help="script text, or @path/to/file")
    ap.add_argument("--out", help="write design JSON (compose.py compatible)")
    ap.add_argument("--storyboard", help="write the full storyboard JSON")
    ap.add_argument("--pace-cjk", type=float, default=5.0)
    ap.add_argument("--pace-en", type=float, default=2.8)
    ap.add_argument("--gap-ms", type=int, default=350)
    ap.add_argument("--offset-ms", type=int, default=0)
    ap.add_argument("--length-ms", type=int)
    ap.add_argument("--gain-db", type=float, default=0.0)
    ap.add_argument("--source", choices=("bank", "query"), default="bank")
    ap.add_argument("--per-line", type=int, default=2)
    ap.add_argument("--validate", action="store_true")
    a = ap.parse_args(argv)
    if a.text and a.text.startswith("@"):
        text = open(a.text[1:], encoding="utf-8").read()
    elif a.text:
        text = a.text
    else:
        text = sys.stdin.read()
    if not text.strip():
        print(json.dumps({"ok": False, "error": "EMPTY_TEXT"}))
        return 2
    rep = scan(text, a.pace_cjk, a.pace_en, a.gap_ms, a.offset_ms,
               a.length_ms, a.gain_db, a.source, a.per_line)
    if a.validate:
        rep["validation"] = validate_cues(rep["design"])
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(rep["design"], f, ensure_ascii=False, indent=2)
    if a.storyboard:
        with open(a.storyboard, "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False, indent=2)
    print(json.dumps(rep, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
