#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Turn natural-language sound demands into a SEDS design document (deterministic).

The synthesis chain requires a structured SEDS JSON (pitch, timbre, envelope,
kind, loudness...). Agents and humans usually describe a sound in words instead
("一个短暂的上升木质音 C5 E5 G5，400ms，-16 LUFS"). This script bridges the two:
it parses the free text into SEDS entries with deterministic heuristics — no LLM,
no heavy dependencies — then writes a design JSON that `synth_seds.py` can render
directly.

Usage:
    nl_to_seds.py "上升木质三连音 C5 E5 G5 400ms -16LUFS 商用" --out design.json
    nl_to_seds.py "error buzz 150ms" "marimba success chime" --out design.json
    nl_to_seds.py in.txt --module myapp --platform mobile --out design.json
    nl_to_seds.py --probe "glass bell 3秒 明亮"         # parse-only preview

Supported patterns (Chinese + English, mixed freely):
  pitch tokens : C5 E5 G5 / A4 / 440 / 880Hz  (->) or 空格 分音符
  contour      : 上行/上升/up/ascending -> "up"; 下行/下降/down -> "down"
  timbre       : 木质/木琴/marimba/wood 玻璃/铃/bell/glass 正弦/sine 三角/triangle 噪声/noise 带通/bandpass
  kind         : 滑音/glide/sweep  气流/airflow/wind  敲击/struck/impact  铃/bell
  duration     : 400ms / 0.4s / 2秒 / 短/中/长(默认 短=150 中=400 长=1200)
  loudness     : -16LUFS / -12lufs / 响度-18 / 响亮(louder)->偏大 柔和(softer)->偏小
  intent       : success/error/warning/notification/alert/confirm/起效/错误/警告/通知/点击/碰撞/爆炸...
  license      : commercial_safe / 商用 / CC0 / royalty_free / any
  layer hint   : "2音"/"三连音"/"两音"/"note3" -> number of pitch notes
  envelope     : 短促(attack<10 decay短) / 圆润(attack 8-20) / 缓起(attack 40+)
  reverb/空间  : 混响/湿/空灵 -> 长 release + reverb note 参数
"""

import argparse
import json
import os
import re
import sys

# ---------------------------------------------------------------------------
# Lexicon tables. Deterministic, auditable, bilingual.
# ---------------------------------------------------------------------------
TIMBRE_MAP = [
    (("marimba", "木琴", "木质", "木"), "marimba"),
    (("wood", "木头", "木质板"), "wood"),
    (("bell", "玻璃", "钟", "铃", "清脆"), "bell"),
    (("sine", "正弦", "纯音"), "sine"),
    (("triangle", "三角"), "triangle"),
    (("noise", "噪声", "噪音", "白噪", "嘶", "嗡嗡", "buzz", "hum"), "noise"),
    (("bandpass", "带通"), "bandpass"),
]

KIND_MAP = [
    (("glide", "滑音", "sweep", "上滑", "嗖", "whoosh", "呼啸"), "glide"),
    (("airflow", "气流", "风", "breath", "气息"), "airflow"),
    (("struck", "敲击", "打击", "impact", "碰撞", "撞击", "敲"), "struck"),
    (("bell", "铃声", "钟声"), "bell"),
]

CONTOUR_MAP = [
    (("up", "上行", "上升", "升高", "ascending", "走高"), "up"),
    (("down", "下行", "下降", "降低", "descending", "走低", "跌落"), "down"),
    (("flat", "平", "水平", "持平", "steady"), "flat"),
]

INTENT_MAP = [
    (("success", "成功", "完成", "done", "complete", "通过", "确定"), "success"),
    (("error", "错误", "失败", "fail", "拒绝", "异常"), "error"),
    (("warning", "警告", "warning", "提醒", "注意", "告警"), "warning"),
    (("notification", "通知", "通知", "notification", "推送", "消息"), "notification"),
    (("alert", "警报", "alarm", "alert", "闹钟", "警示", "紧急"), "alert"),
    (("confirm", "确认", "confirm", "提交", "发送"), "confirm"),
    (("click", "点击", "click", "轻点", "按键", "button"), "click"),
    (("pickup", "拾取", "收集", "pickup", "金币", "coin", "获得"), "pickup"),
    (("explosion", "爆炸", "explosion", "boom", "爆破", "轰"), "explosion"),
    (("whoosh", "飞掠", "穿越", "whoosh", "风声掠过", "挥动", "swish"), "whoosh"),
    (("step", "脚步", "footstep", "步"), "step"),
]

CATEGORY_MAP = [
    (("feedback", "反馈", "操作反馈", "ui"), "feedback"),
    (("notification", "通知", "提醒"), "notification"),
    (("alert", "警告", "警报", "告警"), "alert"),
    (("game", "游戏", "玩法", "战斗", "拾取"), "game"),
    (("ambient", "环境", "氛围", "背景"), "ambient"),
]

LICENSE_MAP = [
    (("commercial_safe", "商用", "cc0", "免费商用"), "commercial_safe"),
    (("royalty_free", "免版税", "royalty"), "royalty_free"),
    (("any", "任意"), "any"),
]

# Rough word -> duration_ms for vague length words (0 means "unset").
DURATION_WORD = {
    "短": 150, "short": 150,  "极短": 80, "tiny": 80,
    "清脆": 160, "轻": 200, "mid": 400, "中": 400, "中等": 400,
    "长": 1200, "long": 1200, "较长": 1800, "hold": 2400,
    "秒": 1000, "持续": 900, "sustained": 900,
}

# (regex, multiplier) ordering matters: longer units first.
DURATION_RE = [
    (r"(\d+(?:\.\d+)?)\s*(?:毫秒|ms|msec)", 1.0),
    (r"(\d+(?:\.\d+)?)\s*(?:秒|s\b|sec)", 1000.0),
]

LOUDNESS_RE = [
    (r"(-?\d+(?:\.\d+)?)\s*(?:lufs|LUFS|Lufs)", 1.0),  # -16LUFS / -14 lufs
    (r"(?:lufs|LUFS)[=:]?\s*(-?\d+(?:\.\d+)?)", 1.0),  # LUFS=-16
    (r"(?:响度|音量)[=:]?\s*(-?\d+(?:\.\d+)?)", 1.0),
    (r"(-?\d{1,3}(?:\.\d+)?)\s*dB", 1.0),
]

NOTE_RE = re.compile(r"\b([A-Ga-g][#b]?)\s*(-?\d)\b|\b(\d{2,5})\s*(?:hz|Hz)?\b")
PITCH_ARROW = re.compile(r"\s*(?:->|→)\s*")


def _find_first(text, table):
    """Return the first listed value whose any alias appears in text."""
    low = text.lower()
    for aliases, value in table:
        for a in aliases:
            if a.lower() in low:
                return value
    return None


def _next_note(note, steps):
    """Move a note string (e.g. 'C5') up/down by letter steps, wrapping within an octave."""
    letters = ["C", "D", "E", "F", "G", "A", "B"]
    if not re.match(r"^[A-G]#?-?\d$", note) and not re.match(r"^[A-G]#?-\d$", note):
        return note
    m = re.match(r"^([A-G])(#?)(-?\d)$", note)
    letter, sharp, octave = m.group(1), m.group(2), int(m.group(3))
    idx = letters.index(letter)
    new_idx = idx + steps
    new_oct = octave + (new_idx // 7)
    new_idx %= 7
    # Chromatic sharps only make sense on C D F G A; flatten if not.
    return "%s%s%d" % (letters[new_idx], sharp if new_idx in (0, 1, 3, 4, 5) else "", new_oct)


def _extract_duration(text):
    for pat, mult in DURATION_RE:
        m = re.search(pat, text)
        if m:
            return round(float(m.group(1)) * mult), True
    low = re.sub(r"\d+", "", text.lower())
    best = None
    for word, ms in DURATION_WORD.items():
        if word.lower() in low and (best is None or ms > best[0]):
            best = (ms, word)
    if best:
        return best[0], False
    return None, False


def _extract_loudness(text):
    for pat, _ in LOUDNESS_RE:
        m = re.search(pat, text)
        if m:
            v = float(m.group(1))
            if -60 <= v <= 0:
                return v
    if re.search(r"响亮|更大声|louder|大声", text, re.I):
        return -14.0
    if re.search(r"柔和|轻柔|轻的|softer|quiet|小声", text, re.I):
        return -26.0
    return None


def _extract_pitch(text, explicit_notes):
    """Return pitch string preserving explicit order, or None."""
    if explicit_notes:
        return "->".join(explicit_notes)
    return None


def _notes_in_text(text):
    """Collect pitch tokens in order: C5, A4, 440, 880Hz ..."""
    out = []
    low = text
    for m in re.finditer(NOTE_RE, low):
        if m.group(1):
            out.append("%s%s" % (m.group(1).upper().replace("#", "#"), m.group(2)))
        elif m.group(3):
            out.append(m.group(3))
    # dedupe preserving order
    seen = []
    for o in out:
        if o not in seen:
            seen.append(o)
    return seen


def _explicit_note_tokens(text):
    """Return note tokens that appear as isolated pitch tokens, not 3-digit durations."""
    out = []
    # note+octave like C5, G#4
    for m in re.finditer(r"\b([A-Ga-g][#b]?)(-?\d)\b", text):
        out.append("%s%s" % (m.group(1).upper(), m.group(2)))
    # hz numbers: 440 / 880Hz
    for m in re.finditer(r"\b(\d{3,5})\s*(?:hz)?\b", text, re.I):
        out.append(m.group(1))
    return out


def _envelope_from_text(text, dur_ms):
    low = re.sub(r"\d+", "", text.lower())
    env = {"attack_ms": 4, "decay_ms": 200, "sustain_ms": 0, "release_ms": 60}
    if re.search(r"短促|干脆|tick|sharp|短击", low):
        env = {"attack_ms": 2, "decay_ms": 120, "sustain_ms": 0, "release_ms": 30}
    elif re.search(r"圆润|柔和起|软起|mellow|soft", low):
        env = {"attack_ms": 12, "decay_ms": 220, "sustain_ms": 0, "release_ms": 90}
    elif re.search(r"缓起|渐入|fade in|缓慢", low):
        env = {"attack_ms": 60, "decay_ms": 300, "sustain_ms": 0, "release_ms": 120}
    elif re.search(r"混响|空灵|湿声|reverb|空间感", low):
        env = {"attack_ms": 8, "decay_ms": min(800, int(dur_ms * 0.75)),
               "sustain_ms": 0, "release_ms": 180}
    # scale decay with duration when no explicit envelope words
    if env["decay_ms"] <= 200 and dur_ms > 600:
        env["decay_ms"] = min(int(dur_ms * 0.6), 700)
    return env


def _category_from_text(text):
    return _find_first(text, CATEGORY_MAP) or "feedback"


def _intent_from_text(text):
    return _find_first(text, INTENT_MAP) or "generic"


def _id_from_text(text, idx):
    """Slugify english tokens -> stable snake_case id; CJK falls back to cat+idx."""
    # strip duration units / numbers so "150ms" doesn't enter the id
    clean = re.sub(r"\b\d+(?:\.\d+)?\s*(?:ms|msec|秒|s)\b", " ", text, flags=re.I)
    clean = re.sub(r"-?\d+(?:\.\d+)?\s*(?:lufs|LUFS|db|dB)", " ", clean)
    clean = re.sub(r"[-+]?\d+c?\b|[-+]?\d+", " ", clean)
    toks = re.findall(r"[a-z]+", clean.lower())
    if toks:
        keep = [t for t in toks if t not in
                ("a", "an", "the", "and", "of", "to", "for", "with", "in", "on")]
        stem = "_".join(keep[:3]) if keep else "sfx"
    else:
        # CJK fallback: use intent/category so ids stay valid ASCII and readable
        intent = _intent_from_text(text)
        stem = intent if intent != "generic" else _category_from_text(text)
        stem = "%s_%d" % (stem, idx + 1)
    return re.sub(r"[^a-z0-9_]", "_", stem).strip("_") or ("sfx%d" % (idx + 1))


def parse(text, idx=0, base_id=None):
    """Parse one natural-language demand into a SEDS entry dict."""
    t = text.strip()
    if not t:
        return None
    notes = _explicit_note_tokens(t)
    dur_ms, dur_explicit = _extract_duration(t)
    if dur_ms is None:
        dur_ms = 400
    lufs = _extract_loudness(t)
    timbre = _find_first(t, TIMBRE_MAP)
    kind = _find_first(t, KIND_MAP)
    contour = _find_first(t, CONTOUR_MAP)
    intent = _intent_from_text(t)
    category = _category_from_text(t)
    lic = _find_first(t, LICENSE_MAP) or "commercial_safe"

    # kind/timbre consistency: bell kind implies bell timbre unless stated.
    if kind == "bell" and timbre is None:
        timbre = "bell"
    if kind == "struck" and timbre is None:
        timbre = "marimba"
    if kind == "airflow" and timbre is None:
        timbre = "noise"
    if kind == "glide" and timbre is None:
        timbre = "sine"

    pitch = _extract_pitch(t, notes)
    if pitch is None:
        # synthesize a reasonable default pitch from intent/contour
        if timbre in ("marimba", "wood", "bell"):
            base_note = {"success": "C5", "error": "E4", "warning": "G4",
                         "notification": "A5", "alert": "F5", "confirm": "C6",
                         "pickup": "G5", "click": "C6", "explosion": "C3",
                         "whoosh": "A4", "step": "C4"}.get(intent, "C5")
        else:
            base_note = "C5"
        if contour == "up":
            pitch = "%s->%s->%s" % (base_note, _next_note(base_note, 2),
                                    _next_note(base_note, 4))
        elif contour == "down":
            pitch = "%s->%s" % (base_note, _next_note(base_note, -2))
        else:
            pitch = base_note

    env = _envelope_from_text(t, dur_ms)
    entry = {
        "id": base_id or _id_from_text(t, idx),
        "trigger": t,
        "intent": intent,
        "category": category,
        "license": lic,
        "timbre": timbre,
        "kind": kind or "struck",
        "pitch": pitch,
        "contour": contour or ("up" if "->" in pitch else "flat"),
        "envelope": env,
        "duration_ms": int(dur_ms),
        "loudness_lufs": round(lufs, 1) if lufs is not None else -18.0,
        "true_peak_db": -1.5,
        "channel": "mono",
        "sample_rate": 48000,
        "notes": "auto-generated from NL: %s" % t,
    }
    return entry


def build_document(texts, module_name=None, platform="mobile", defaults=None):
    doc = {
        "module": {
            "name": module_name or "nl_auto",
            "platform": platform,
            "defaults": defaults or {"sample_rate": 48000, "channels": "mono",
                                     "true_peak_db": -1.5, "format": "wav"},
        },
        "sfx": [],
    }
    for i, t in enumerate(texts):
        e = parse(t, idx=i)
        if e:
            doc["sfx"].append(e)
    return doc


def main(argv=None):
    ap = argparse.ArgumentParser(description="NL -> SEDS design document (deterministic).")
    ap.add_argument("inputs", nargs="*", help="queries; a .txt file is read line by line")
    ap.add_argument("--out", default=None, help="write design JSON here; else print")
    ap.add_argument("--module", default=None, help="module.name")
    ap.add_argument("--platform", default="mobile")
    ap.add_argument("--probe", action="store_true",
                    help="parse-only, print JSON, do not validate")

    args = ap.parse_args(argv)

    texts = []
    for token in args.inputs or []:
        if os.path.isfile(token):
            with open(token, encoding="utf-8") as f:
                texts.extend(line.strip() for line in f if line.strip()
                             and not line.startswith("#"))
        else:
            texts.append(token)
    if not texts:
        print(json.dumps({"error": "no queries"}), file=sys.stderr)
        return 2

    doc = build_document(texts, module_name=args.module, platform=args.platform)

    if not args.probe:
        try:
            import validate_seds as V
            issues = V.semantic_check(doc)
            errs = [i for i in issues if i.get("level") == "ERROR"]
            if errs:
                for e in errs:
                    print(json.dumps(e, ensure_ascii=False), file=sys.stderr)
                print(json.dumps({"warning": "semantic issues (see stderr), "
                                 "output written anyway"}, ensure_ascii=False),
                      file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"warning": "validation skipped: %s" % exc},
                             ensure_ascii=False), file=sys.stderr)

    out = json.dumps(doc, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(out)
        print(json.dumps({"written": os.path.abspath(args.out),
                          "entries": len(doc["sfx"])}, ensure_ascii=False))
    else:
        print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())