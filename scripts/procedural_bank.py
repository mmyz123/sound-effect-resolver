#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reproducible procedural sound bank (code-as-assets).

A curated catalog of sound *designs* (recipe + parameters), not WAV files. Any
entry can be rendered offline, deterministically, to a 16-bit WAV with only the
Python stdlib. This is the middle layer between 18 curated CC0 clips and a
heavyweight generative model: broad coverage, instant, license-clean, and
byte-identical on every machine.

CLI:
  python scripts/procedural_bank.py list [--family F] [--json]
  python scripts/procedural_bank.py search "mechanical keyboard" [--limit 10]
  python scripts/procedural_bank.py render --out DIR [--id ID | --family F]
  python scripts/procedural_bank.py render-one ID --out FILE

`search` and `best_match` reuse the same lexical/license scorer as the curated
library, so a bank entry behaves exactly like a library entry in resolve.py.
"""

import argparse
import hashlib
import json
import math
import os
import random
import struct
import sys
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BANK_PATH = os.path.join(ROOT, "library", "procedural_bank.json")
SR = 22050


# ---------------------------------------------------------------------------
# Catalog construction (deterministic; the generated JSON is the shipped file)
# ---------------------------------------------------------------------------

# Chinese intent hints. Without these a query like "雨声 环境" scores zero
# against an all-English catalog — unacceptable for the primary user language.
CN_HINTS = {
    "click": "点击 按键", "ui": "界面 提示音", "notification": "通知 提醒",
    "chime": "提示音 铃声", "confirm": "确认", "success": "成功",
    "error": "错误 失败", "warning": "警告", "alert": "警报 报警",
    "buzz": "蜂鸣", "sweep": "扫频", "whoosh": "嗖声 转场",
    "impact": "撞击", "hit": "打击", "boom": "爆炸",
    "explosion": "爆炸", "blast": "爆炸", "thud": "闷响",
    "ambient": "环境 背景", "rain": "雨声 下雨", "wind": "风声",
    "fire": "火焰 火声", "water": "水声", "ocean": "海浪",
    "forest": "森林", "night": "夜晚", "city": "城市",
    "loop": "循环", "step": "脚步", "footstep": "脚步 走路",
    "walk": "走路", "game": "游戏", "jump": "跳跃", "laser": "激光",
    "shield": "护盾", "power": "升级 强化", "damage": "受伤",
    "heal": "治疗 回血", "reload": "换弹", "sword": "挥剑",
    "magic": "魔法", "coin": "金币", "level": "升级", "over": "结束",
    "chip": "芯片 八位机", "8bit": "8位 复古", "retro": "复古",
    "animal": "动物", "dog": "狗 犬吠", "cat": "猫 喵",
    "bird": "鸟 鸟叫", "cow": "牛", "frog": "青蛙", "bee": "蜜蜂",
    "wolf": "狼", "cricket": "蟋蟀", "mechanical": "机械",
    "door": "门 开门 关门", "typewriter": "打字机", "camera": "快门 相机",
    "clock": "时钟 滴答", "foley": "拟音", "pluck": "拨弦 弹奏",
    "guitar": "吉他", "harp": "竖琴", "piano": "钢琴", "bell": "铃声",
    "music": "音乐 乐器", "note": "音符", "bass": "低音",
    "droplet": "水滴 滴水", "drip": "滴水", "bubble": "气泡 冒泡",
    "stream": "溪流 水流", "river": "河流", "splash": "溅水 落水",
    "pour": "倒水", "boil": "沸腾 烧水", "sizzle": "嘶嘶 煎炸",
    "vehicle": "交通工具 车辆", "car": "汽车", "taxi": "出租车",
    "train": "火车 列车", "plane": "飞机", "airplane": "飞机",
    "bus": "公交车", "truck": "卡车", "motorcycle": "摩托车",
    "engine": "引擎 发动机", "motor": "引擎 马达", "horn": "喇叭 鸣笛",
    "brake": "刹车", "siren": "警笛 警车", "accelerate": "加速",
    "gun": "枪 枪声", "gunshot": "枪声 射击", "shoot": "射击 开枪",
    "rifle": "步枪", "pistol": "手枪", "shotgun": "霰弹枪",
    "ricochet": "跳弹 弹跳", "battle": "战斗", "clash": "金属交锋 刀剑",
    "swordfight": "打斗 兵器", "arrow": "箭 弓箭", "explode": "爆炸",
    "voice": "人声 语音", "speech": "语音 说话", "speak": "说话",
    "alarmclock": "闹钟", "timer": "计时器 定时器", "countdown": "倒计时",
}


def build_bank():
    """Return the bank dict. Every entry: recipe + params + scene metadata."""
    e = []

    def add(family, name, recipe, params, tags, keywords, prompt, dur, license="commercial_safe"):
        corpus = " ".join([family, name, prompt] + list(tags) + list(keywords)).lower()
        cn = []
        for key, words in CN_HINTS.items():
            if key in corpus:
                cn.extend(words.split())
        e.append({
            "id": "%s_%s" % (family, name),
            "family": family,
            "recipe": recipe,
            "params": params,
            "sceneTags": tags + cn,
            "keywords": list(keywords) + cn,
            "prompt": prompt,
            "license": license,
            "duration_ms": dur,
            "priority": 1,
        })

    # --- UI clicks (14) -----------------------------------------------------
    clicks = [
        ("tap",      1600, 0.7, 14, 0.20, 1, "soft finger tap"),
        ("soft",     1200, 0.8, 22, 0.12, 1, "soft muted click"),
        ("hard",     2800, 0.5, 10, 0.45, 1, "crisp hard click"),
        ("mechanical", 1900, 0.4, 12, 0.55, 1, "mechanical switch click"),
        ("toggle_on", 2100, 0.6, 16, 0.28, 2, "toggle switch on"),
        ("toggle_off", 1500, 0.6, 16, 0.28, 2, "toggle switch off"),
        ("hover",    3200, 0.9, 8,  0.10, 1, "light hover tick"),
        ("confirm",  1750, 0.7, 24, 0.20, 1, "UI confirm click"),
        ("cancel",    950, 0.6, 26, 0.18, 1, "UI cancel click"),
        ("checkbox", 2400, 0.5, 11, 0.40, 1, "checkbox tick"),
        ("radio",    2000, 0.5, 13, 0.38, 1, "radio button select"),
        ("pop",       760, 0.8, 30, 0.15, 1, "soft UI pop"),
        ("tick",     3600, 0.9, 6,  0.08, 1, "clock tick"),
        ("double",   2200, 0.6, 18, 0.25, 2, "double click"),
    ]
    for name, freq, tone, dec, noise, hits, prompt in clicks:
        add("ui", "click_" + name, "click",
            {"freq": freq, "tone": tone, "decay_ms": dec, "noise": noise,
             "hits": hits, "hit_gap_ms": 42},
            ["ui", "click", "button", "tap", name.split("_")[0]],
            [name.replace("_", " "), "click", "button", "ui"], prompt, 180)

    # --- notification chimes (12) ------------------------------------------
    chimes = [
        ("chime_soft",   [523, 659], 320, 0, "soft notification chime"),
        ("chime_bright", [659, 880, 1175], 260, 0, "bright notification chime"),
        ("chime_low",    [392, 523], 420, 0, "low notification chime"),
        ("success",      [523, 659, 784, 1047], 300, 0, "success jingle"),
        ("coin",         [988, 1319], 180, 0, "coin pickup"),
        ("pickup",       [784, 988], 200, 0, "item pickup"),
        ("levelup",      [523, 659, 784, 1047, 1319], 220, 0, "level up fanfare"),
        ("message",      [740, 880], 240, 0, "new message chime"),
        ("calendar",     [587, 784], 280, 0, "calendar reminder"),
        ("timer_done",   [880, 1109], 250, 0, "timer complete"),
        ("bell_door",    [1047, 1568], 520, 1, "door bell"),
        ("glass_ping",   [1319, 1976], 600, 1, "glass ping"),
    ]
    for name, notes, dec, inharm, prompt in chimes:
        add("ui", name, "chime",
            {"notes": notes, "decay_ms": dec, "inharmonic": inharm,
             "note_gap_ms": 85},
            ["ui", "notification", "chime", "confirm", "success"],
            [name.replace("_", " "), "chime", "notification", "bell"], prompt, dec + 220)

    # --- error / alert (10) -------------------------------------------------
    alerts = [
        ("error_buzz",    215, 432, 0.08, 260, "error buzzer"),
        ("warning",       330, 660, 0.10, 300, "warning alert"),
        ("fail",          180, 360, 0.12, 340, "failure alert"),
        ("alarm_short",   620, 880, 0.14, 280, "short alarm"),
        ("alarm_pulse",   740, 740, 0.20, 600, "pulsed alarm"),
        ("glitch",        240, 1200, 0.30, 180, "digital glitch"),
        ("deny",          160, 220, 0.06, 200, "access denied"),
        ("low_battery",   880, 660, 0.05, 420, "low battery beep"),
        ("critical",      520, 390, 0.16, 700, "critical alert"),
        ("invalid",       300, 240, 0.09, 220, "invalid input buzz"),
    ]
    for name, f0, f1, wob, dec, prompt in alerts:
        add("ui", name, "alert",
            {"f0": f0, "f1": f1, "wobble": wob, "decay_ms": dec,
             "square": 0.6, "pulses": 2 if "pulse" in name else 1},
            ["ui", "error", "alert", "warning", "buzz"],
            [name.replace("_", " "), "error", "buzz", "alert"], prompt, dec + 120)

    # --- transitions (10) ---------------------------------------------------
    sweeps = [
        ("whoosh_up",     300, 1800, 420, 0.55, "rising whoosh"),
        ("whoosh_down",   1800, 300, 420, 0.55, "falling whoosh"),
        ("fast_up",       500, 3000, 180, 0.65, "fast rising sweep"),
        ("fast_down",     3000, 400, 180, 0.65, "fast falling sweep"),
        ("soft_whoosh",   600, 1200, 500, 0.30, "soft transitions"),
        ("rise_shimmer",  700, 2400, 700, 0.20, "shimmering rise"),
        ("fall_drop",     1200, 120, 300, 0.45, "falling drop"),
        ("swoosh",        900, 500, 260, 0.75, "swoosh"),
        ("zap_up",        800, 4000, 140, 0.40, "rising zap"),
        ("reverse",       200, 900, 650, 0.35, "reverse swell"),
    ]
    for name, f0, f1, dur, noise, prompt in sweeps:
        add("transition", name, "sweep",
            {"f0": f0, "f1": f1, "noise": noise, "curve": "exp"},
            ["transition", "whoosh", "sweep", "ui"],
            [name.replace("_", " "), "whoosh", "sweep", "transition"], prompt, dur)

    # --- impacts (12) -------------------------------------------------------
    impacts = [
        ("hit_soft",     120, 55, 90, 900, "soft impact"),
        ("hit_hard",     180, 70, 130, 2200, "hard impact"),
        ("thud",          90, 45, 110, 500, "low thud"),
        ("boom",          70, 40, 320, 600, "boom explosion"),
        ("blast",         85, 48, 420, 1200, "blast"),
        ("punch",        150, 65, 90, 1600, "punch hit"),
        ("knock",        220, 90, 70, 1100, "knock on wood"),
        ("slam",         110, 50, 160, 1900, "door slam"),
        ("crash",        200, 80, 380, 3000, "crash collision"),
        ("drum_hit",     140, 60, 180, 800, "drum hit"),
        ("sub_drop",      55, 35, 500, 200, "sub bass drop"),
        ("metal_hit",    420, 180, 200, 2600, "metal impact"),
    ]
    for name, body, rum, ndec, crack, prompt in impacts:
        add("impact", name, "impact",
            {"body": body, "rumble": rum, "noise_decay_ms": ndec,
             "crack": crack, "crack_ms": 12},
            ["impact", "hit", "boom", "explosion", "game"],
            [name.replace("_", " "), "impact", "hit", "boom"], prompt,
            min(900, ndec + 160))

    # --- ambient beds (12) --------------------------------------------------
    beds = [
        ("rain",       "pink", 0.18, 0.35, "rain ambience"),
        ("wind",       "pink", 0.09, 0.22, "wind ambience"),
        ("fire",       "brown", 0.22, 0.45, "fire crackle ambience"),
        ("stream",     "white", 0.35, 0.25, "flowing water"),
        ("ocean",      "pink", 0.12, 0.12, "ocean waves"),
        ("forest",     "pink", 0.16, 0.18, "forest ambience"),
        ("city_hum",   "brown", 0.10, 0.08, "distant city hum"),
        ("night",      "pink", 0.06, 0.10, "night ambience"),
        ("fan",        "brown", 0.14, 0.05, "fan hum"),
        ("cave",       "pink", 0.05, 0.09, "cave ambience"),
        ("traffic",    "brown", 0.20, 0.15, "traffic bed"),
        ("white_hiss", "white", 0.60, 0.02, "white noise bed"),
    ]
    for name, color, lp, swell, prompt in beds:
        add("ambient", name, "bed",
            {"color": color, "lp": lp, "swell_hz": swell},
            ["ambient", "loop", "environment", "bed"],
            [name.replace("_", " "), "ambient", "loop", "environment"], prompt, 1500)

    # --- footsteps (10) -----------------------------------------------------
    steps = [
        ("concrete", 110, 70, 0.35, "footstep on concrete"),
        ("wood",     150, 90, 0.30, "footstep on wood"),
        ("metal",    260, 60, 0.75, "footstep on metal"),
        ("gravel",   120, 130, 0.65, "footstep on gravel"),
        ("sand",      90, 150, 0.30, "footstep on sand"),
        ("grass",    100, 120, 0.25, "footstep on grass"),
        ("tile",     190, 75, 0.45, "footstep on tile"),
        ("snow",      80, 110, 0.20, "footstep in snow"),
        ("boot",      95, 85, 0.40, "heavy boot step"),
        ("run",      135, 100, 0.50, "running footstep"),
    ]
    for name, thump, ndec, bright, prompt in steps:
        add("step", name, "step",
            {"thump": thump, "noise_decay_ms": ndec, "brightness": bright,
             "count": 2 if name == "run" else 1},
            ["footstep", "walk", "game", "impact"],
            [name.replace("_", " "), "footstep", "step", "walk"], prompt, 320)

    # --- game actions (12) --------------------------------------------------
    games = [
        ("jump",      "sweep", {"f0": 300, "f1": 900, "noise": 0.1, "curve": "exp"}, "jump action"),
        ("laser",     "sweep", {"f0": 2400, "f1": 300, "noise": 0.25, "curve": "exp"}, "laser zap"),
        ("shield",    "chime", {"notes": [392, 523, 784], "decay_ms": 340, "inharmonic": 0}, "shield activate"),
        ("powerup",   "chime", {"notes": [523, 784, 1047, 1568], "decay_ms": 200, "inharmonic": 0}, "power up"),
        ("damage",    "alert", {"f0": 260, "f1": 130, "wobble": 0.10, "decay_ms": 220, "square": 0.4, "pulses": 1}, "damage taken"),
        ("heal",      "chime", {"notes": [659, 880, 1109], "decay_ms": 300, "inharmonic": 0}, "heal effect"),
        ("reload",    "click", {"freq": 900, "tone": 0.4, "decay_ms": 18, "noise": 0.6, "hits": 3, "hit_gap_ms": 70}, "weapon reload"),
        ("sword",     "sweep", {"f0": 1800, "f1": 500, "noise": 0.7, "curve": "lin"}, "sword slash"),
        ("magic",     "chime", {"notes": [880, 1175, 1568, 2093], "decay_ms": 420, "inharmonic": 1}, "magic spell"),
        ("explode",   "impact", {"body": 80, "rumble": 42, "noise_decay_ms": 480, "crack": 1800, "crack_ms": 14}, "explosion"),
        ("teleport",  "sweep", {"f0": 200, "f1": 3000, "noise": 0.45, "curve": "exp"}, "teleport"),
        ("game_over", "chime", {"notes": [523, 440, 349, 262], "decay_ms": 360, "inharmonic": 0}, "game over"),
    ]
    for name, recipe, params, prompt in games:
        add("game", name, recipe, params,
            ["game", "action", recipe],
            [name.replace("_", " "), "game", "action"], prompt, 700)

    # --- 8-bit chips (12) ---------------------------------------------------
    chips = [
        ("coin8",      [988, 1319], 60, "square", "8-bit coin"),
        ("jump8",      [392, 523, 784], 55, "square", "8-bit jump"),
        ("laser8",     [1600, 1200, 800, 400], 40, "square", "8-bit laser"),
        ("power8",     [523, 659, 784, 1047], 65, "square", "8-bit power up"),
        ("hurt8",      [440, 330, 220], 70, "square", "8-bit hurt"),
        ("select8",    [880], 45, "square", "8-bit select"),
        ("confirm8",   [659, 880], 55, "square", "8-bit confirm"),
        ("error8",     [220, 196], 110, "square", "8-bit error"),
        ("level8",     [523, 659, 784, 1047, 1319], 70, "square", "8-bit level up"),
        ("tri_chime",  [784, 988, 1175], 90, "tri", "8-bit triangle chime"),
        ("square_arp", [523, 659, 784, 659], 50, "square", "8-bit arpeggio"),
        ("noise_hit",  [220], 60, "square", "8-bit noise hit"),
    ]
    for name, notes, note_ms, wave_t, prompt in chips:
        add("chip", name, "chip",
            {"notes": notes, "note_ms": note_ms, "wave": wave_t},
            ["8bit", "chip", "retro", "game"],
            [name.replace("_", " "), "8bit", "chip", "retro"], prompt,
            len(notes) * note_ms + 80)

    # --- animal-ish calls (8) ----------------------------------------------
    calls = [
        ("dog",   280, 640, 2.1, 14, "dog bark"),
        ("cat",   420, 720, 2.1, 12, "cat meow"),
        ("bird",  1800, 2600, 2.5, 22, "bird chirp"),
        ("cow",   160, 240, 2.0, 6, "cow moo"),
        ("frog",  180, 320, 2.0, 9, "frog croak"),
        ("cricket", 3200, 4200, 2.3, 30, "cricket chirp"),
        ("wolf",  220, 480, 2.0, 8, "wolf howl"),
        ("bee",   620, 780, 2.4, 40, "bee buzz"),
    ]
    for name, f0, f1, form, vib, prompt in calls:
        add("call", name, "call",
            {"f0": f0, "f1": f1, "formant": form, "vibrato_hz": vib},
            ["animal", "creature", "nature"],
            [name, "animal", "call"], prompt, 520)

    # --- mechanical (10) ----------------------------------------------------
    mechs = [
        ("door_open",  [(0, 320, .5, 60), (180, 220, .6, 90)], "door open"),
        ("door_close", [(0, 180, .7, 80), (140, 90, .8, 120)], "door close"),
        ("typewriter", [(0, 1800, .8, 16), (55, 1500, .8, 16), (110, 1900, .8, 16)], "typewriter keys"),
        ("camera",     [(0, 2600, .9, 10), (45, 1200, .7, 18)], "camera shutter"),
        ("relay",      [(0, 900, .5, 22), (80, 700, .5, 26)], "relay click"),
        ("engine",     [(0, 90, .3, 400), (300, 120, .3, 500)], "engine start"),
        ("zipper",     [(i * 22, 1400 + i * 40, .7, 12) for i in range(10)], "zipper"),
        ("gear",       [(0, 500, .6, 40), (90, 600, .6, 40), (180, 550, .6, 40)], "gear turn"),
        ("clock",      [(0, 3000, .9, 8), (500, 3000, .9, 8)], "clock ticking"),
        ("stapler",    [(0, 420, .8, 55)], "stapler"),
    ]
    for name, hits, prompt in mechs:
        parsed = []
        for h in hits:
            if len(h) == 3:  # (offset, freq, decay) -> default noise
                parsed.append([h[0], h[1], 0.5, h[2]])
            else:
                parsed.append(list(h))
        add("mech", name, "click",
            {"hits_raw": parsed, "tone": 0.5, "freq": 1000},
            ["mechanical", "foley", "machine", "click"],
            [name.replace("_", " "), "mechanical", "foley"], prompt,
            max(h[0] + h[3] for h in parsed) + 80)

    # --- plucked notes (10) -------------------------------------------------
    plucks = [
        ("guitar_c", [262, 330, 392, 523], 420, "guitar pluck"),
        ("harp_c",   [523, 659, 784, 1047], 620, "harp pluck"),
        ("kalimba",  [392, 523, 659], 480, "kalimba pluck"),
        ("banjo",    [294, 370, 440], 300, "banjo pluck"),
        ("piano_c",  [262, 330, 392], 700, "piano note"),
        ("marimba",  [440, 554, 659], 350, "marimba note"),
        ("koto",     [330, 440, 587], 520, "koto pluck"),
        ("bass_pluck", [110, 147, 196], 560, "bass pluck"),
        ("bell_pluck", [880, 1109], 800, "bell like pluck"),
        ("glock",    [1047, 1319, 1568], 460, "glockenspiel"),
    ]
    for name, notes, dec, prompt in plucks:
        add("pluck", name, "pluck",
            {"notes": notes, "decay_ms": dec, "note_gap_ms": 110},
            ["music", "pluck", "note", "instrument"],
            [name.replace("_", " "), "pluck", "note", "instrument"], prompt,
            dec + len(notes) * 110)

    # ---- WATER family (44): droplets, bubbles, streams, splashes ----
    surfaces = ["metal", "glass", "wood", "stone", "plastic", "water", "tile", "ice"]
    for surf in surfaces:
        for size in ("tiny", "small", "big"):
            pitch = {"tiny": 1500, "small": 1050, "big": 620}[size]
            add("water", "drip_%s_%s" % (surf, size), "droplet",
                {"rate": {"tiny": 6, "small": 4, "big": 2}[size],
                 "pitch": pitch, "size": {"tiny": 0.6, "small": 0.9, "big": 1.3}[size]},
                ["water", "drip", "droplet", "liquid", surf],
                ["water drip", surf, "water %s drop" % surf, "水滴", "滴水", surf],
                "water droplets dripping on %s surface" % surf, 700)
    for size in ("tiny", "small", "big", "huge"):
        add("water", "bubble_%s" % size, "bubble",
            {"count": {"tiny": 10, "small": 7, "big": 5, "huge": 3}[size],
             "f0": {"tiny": 500, "small": 380, "big": 260, "huge": 170}[size],
             "rise": 2.4},
            ["water", "bubble", "liquid"],
            ["bubbles", "bubbling water", "气泡", "冒泡", "水泡"],
            "rising bubbles in water, %s" % size, 800)
    for kind in ("stream", "river", "creek", "waterfall", "tap", "shower", "fountain"):
        add("water", "flow_%s" % kind, "bed",
            {"color": "pink", "lp": 0.35 if kind not in ("waterfall",) else 0.5,
             "swell_hz": 0.3},
            ["water", "stream", "flow", "ambient"],
            ["water %s" % kind, kind, "flowing water",
             "溪流" if kind in ("stream", "creek") else "水流", kind],
            "flowing water %s, continuous bed" % kind, 1500)
    for kind in ("splash", "plop", "slosh", "pour", "wave", "surf", "boil"):
        add("water", "splash_%s" % kind, "impact",
            {"body": {"splash": 180, "plop": 260, "slosh": 110, "pour": 140,
                      "wave": 70, "surf": 60, "boil": 200}[kind],
             "rumble": 55, "noise_decay_ms": 260, "crack": 0.6, "crack_ms": 10},
            ["water", "splash", "impact", "liquid"],
            ["%s sound" % kind, "water %s" % kind, kind,
             "溅水" if kind == "splash" else "水声", kind],
            "water %s impact" % kind, 500)

    # ---- VEHICLE family (42): engines, horns, brakes, sirens ----
    for veh in ("car", "taxi", "truck", "bus", "motorcycle", "scooter"):
        for rpm in ("idle", "cruise", "accel"):
            f0 = {"idle": 65, "cruise": 95, "accel": 130}[rpm] * \
                 (0.7 if veh in ("scooter", "motorcycle") else 1.0)
            add("vehicle", "%s_%s" % (veh, rpm), "motor",
                {"f0": f0, "harmonics": 5 if rpm == "accel" else 4,
                 "wobble_hz": 7 if rpm == "accel" else 4, "grit": 0.18},
                ["vehicle", "engine", "motor", veh, "transport"],
                ["%s engine" % veh, veh, "car motor", "引擎", "发动机",
                 "汽车" if veh in ("car", "taxi") else veh],
                "%s engine %s loop" % (veh, rpm), 1200)
    for veh in ("car", "taxi", "truck", "bus", "train", "ship"):
        add("vehicle", "horn_%s" % veh, "alert",
            {"f0": {"car": 400, "taxi": 520, "truck": 300, "bus": 350,
                    "train": 280, "ship": 180}[veh],
             "f1": {"car": 480, "taxi": 620, "truck": 360, "bus": 420,
                    "train": 330, "ship": 220}[veh],
             "decay_ms": 480, "pulses": 1, "square": 0.6},
            ["vehicle", "horn", "alert", veh],
            ["%s horn" % veh, "horn", "鸣笛", "喇叭", veh],
            "%s horn honk" % veh, 600)
    for kind in ("car", "train", "bike", "airplane", "helicopter"):
        add("vehicle", "pass_%s" % kind, "sweep",
            {"f0": 900 if kind not in ("train", "airplane") else 500,
             "f1": 300 if kind not in ("airplane",) else 1200,
             "noise": 0.5, "curve": "exp"},
            ["vehicle", "pass", "whoosh", kind],
            ["%s passing" % kind, "vehicle whoosh", kind, "经过", "驶过"],
            "%s passing by whoosh" % kind, 900)
    for siren in ("police", "ambulance", "firetruck", "alarm"):
        add("vehicle", "siren_%s" % siren, "alert",
            {"f0": 420, "f1": 820, "decay_ms": 500, "pulses": 3, "square": 0.3},
            ["vehicle", "siren", "alarm", "warning"],
            ["%s siren" % siren, "siren", "警笛", "警报", siren],
            "%s siren wailing" % siren, 1500)

    # ---- BATTLE family (42): guns, explosions, clashes, ricochets ----
    for gun in ("pistol", "rifle", "shotgun", "smg", "sniper", "cannon"):
        for mode in ("single", "burst"):
            add("battle", "%s_%s" % (gun, mode), "gunshot",
                {"crack_ms": 6 if gun not in ("shotgun", "cannon") else 12,
                 "body": {"pistol": 160, "rifle": 130, "shotgun": 95,
                          "smg": 180, "sniper": 100, "cannon": 55}[gun],
                 "tail_ms": 260 if mode == "single" else 120,
                 "crack_freq": 1800 if gun not in ("cannon",) else 700},
                ["battle", "gun", "gunshot", "shoot", gun],
                ["%s shot" % gun, "gunshot", "gun fire", "枪声", "射击", gun,
                 "连发" if mode == "burst" else "单发"],
                "%s gunshot %s" % (gun, mode), 500 if mode == "single" else 900)
    for kind in ("grenade", "bomb", "mine", "firework", "cannonball", "barrel"):
        add("battle", "explode_%s" % kind, "impact",
            {"body": 90, "rumble": 40, "noise_decay_ms": 420,
             "crack": 1.0, "crack_ms": 14},
            ["battle", "explosion", "blast", "boom"],
            ["%s explosion" % kind, "explosion", "boom", "爆炸", kind],
            "%s explosion blast" % kind, 900)
    for mat in ("sword", "knife", "axe", "shield", "armor", "chain"):
        add("battle", "clash_%s" % mat, "clash",
            {"f0": {"sword": 1400, "knife": 2200, "axe": 900, "shield": 700,
                    "armor": 1100, "chain": 1800}[mat],
             "decay_ms": 260,
             "ratios": [1.0, 2.76, 5.4] if mat != "chain" else [1.0, 1.98, 3.1, 4.7]},
            ["battle", "clash", "metal", "melee", mat],
            ["%s clash" % mat, "metal hit", "sword fight", "金属交锋",
             "刀剑", mat],
            "%s metal clash impact" % mat, 450)
    for kind in ("bullet", "arrow", "ricochet", "whiz", "laser", "plasma"):
        add("battle", "whiz_%s" % kind, "sweep",
            {"f0": 1600 if kind not in ("plasma", "laser") else 900,
             "f1": 400 if kind not in ("plasma",) else 2400,
             "noise": 0.35, "curve": "exp"},
            ["battle", "whiz", "ricochet", "projectile"],
            ["%s whiz" % kind, "ricochet", "projectile pass", kind,
             "跳弹" if kind == "ricochet" else "飞过"],
            "%s flying past" % kind, 500)

    # ---- UI-safe family (40): timers, alarms, voice-like prompts ----
    for n in (1, 2, 3, 5, 10):
        add("ui", "countdown_%d" % n, "click",
            {"hits": n, "hit_gap_ms": 300, "freq": 1200, "noise": 0.2,
             "decay_ms": 22, "tone": 0.7},
            ["ui", "countdown", "timer", "tick"],
            ["countdown %d" % n, "timer ticks", "倒计时", "计时器", "滴答"],
            "%d-second countdown ticks" % n, n * 300 + 80)
    for name, notes in (("start", [523, 659, 784]), ("stop", [784, 659, 523]),
                        ("pause", [523, 523]), ("resume", [523, 784]),
                        ("complete", [523, 659, 784, 1047]), ("fail", [400, 330, 262])):
        add("ui", "timer_%s" % name, "chime",
            {"notes": notes, "note_gap_ms": 110, "decay_ms": 260},
            ["ui", "timer", "notification", name],
            ["timer %s" % name, "timer alert", "计时器", name,
             "完成" if name == "complete" else name],
            "timer %s chime" % name, 110 * len(notes) + 280)
    # Voice-like formant prompts (NOT real speech — flag as synthetic-ish).
    for phrase in ("ding", "bell", "chime", "notice", "ready", "done", "alert"):
        add("ui", "voiceprompt_%s" % phrase, "call",
            {"f0": 320, "f1": 620, "formant": 2.4, "vibrato_hz": 9},
            ["ui", "voice", "speech", "prompt"],
            ["%s voice prompt" % phrase, "spoken notification", "语音提示",
             "人声提示", phrase],
            "synthetic voice-like prompt cue (%s); not real speech" % phrase, 500)
    for kind in ("alarm", "reminder", "warning", "bell", "buzzer"):
        add("ui", "alert_%s" % kind, "alert",
            {"f0": 440 if kind != "buzzer" else 220,
             "f1": 660 if kind != "buzzer" else 260,
             "decay_ms": 300, "pulses": 2 if kind in ("warning", "alarm") else 1,
             "square": 0.5},
            ["ui", "alert", "alarm", "notification"],
            ["%s alert" % kind, "alarm sound", "提醒", "警报", kind],
            "UI %s alert" % kind, 500)

    return {
        "version": 1,
        "description": "Code-as-assets procedural SFX bank. Deterministic, offline, commercial-safe.",
        "sample_rate": SR,
        "license": "commercial_safe",
        "count": len(e),
        "entries": e,
    }


# ---------------------------------------------------------------------------
# Deterministic synthesis
# ---------------------------------------------------------------------------

def _to_frames(samples):
    out = bytearray()
    for s in samples:
        v = int(max(-1.0, min(1.0, s)) * 32767)
        out += struct.pack("<h", v)
    return bytes(out)


def _noise(rng, n, color="white", lp=0.3):
    white = [rng.uniform(-1, 1) for _ in range(n)]
    if color == "white":
        return white
    y = 0.0
    low = []
    for v in white:
        y += lp * (v - y)
        low.append(y)
    if color == "pink":
        return [0.55 * w + 0.45 * l for w, l in zip(white, low)]
    return low  # brown-ish


def _finalize(out, sr):
    """DC removal, RMS normalization, true-peak-safe ceiling, 5ms tail silence."""
    n = len(out)
    if not n:
        return out
    dc = sum(out) / n
    out = [x - dc for x in out]
    rms = math.sqrt(sum(x * x for x in out) / n)
    if rms > 1e-9:
        g = 0.15 / rms
        out = [x * g for x in out]
    peak = max(abs(x) for x in out)
    if peak > 0.89:
        out = [x * (0.89 / peak) for x in out]
    tail = min(n, int(sr * 0.005))
    if tail:
        fade = [i / tail for i in range(tail)]
        out[-tail:] = [v * f for v, f in zip(out[-tail:], fade)]
    return out


def render(entry, sr=SR):
    """Render one bank entry to a list of float samples in [-1, 1]."""
    p = entry.get("params", {})
    recipe = entry.get("recipe", "click")
    dur = max(0.08, min(3.0, entry.get("duration_ms", 500) / 1000.0))
    n = max(64, int(sr * dur))
    seed = int(hashlib.sha256(entry.get("id", "sfx").encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)  # stable across processes / machines

    out = [0.0] * n

    def add_tone(start, freq, amp, decay_s, wave_t="sine"):
        for i in range(start, n):
            t = (i - start) / sr
            env = math.exp(-t / max(1e-4, decay_s))
            if wave_t == "square":
                s = 1.0 if math.sin(2 * math.pi * freq * t) >= 0 else -1.0
            elif wave_t == "tri":
                s = 2.0 / math.pi * math.asin(math.sin(2 * math.pi * freq * t))
            else:
                s = math.sin(2 * math.pi * freq * t)
            out[i] += amp * env * s

    def add_noise(start, amp, decay_s, color="white", lp=0.3, bright=1.0):
        span = n - start
        if span <= 0:
            return
        nb = _noise(rng, span, color, lp)
        if bright < 1.0:
            y = 0.0
            for i in range(span):
                y += bright * (nb[i] - y)
                nb[i] = y
        for i, v in enumerate(nb):
            out[start + i] += amp * math.exp(-i / (sr * max(1e-4, decay_s))) * v

    if recipe == "click":
        hits = p.get("hits_raw")
        if not hits:
            hits = [[k * p.get("hit_gap_ms", 42), p.get("freq", 1600),
                     p.get("noise", 0.3), p.get("decay_ms", 16)]
                    for k in range(max(1, int(p.get("hits", 1))))]
        for off, freq, noise_amt, dec in hits:
            st = int(sr * off / 1000.0)
            add_tone(st, freq, p.get("tone", 0.6), dec / 1000.0)
            add_noise(st, noise_amt, dec / 1000.0, "white", 0.4)

    elif recipe == "chime":
        gap = p.get("note_gap_ms", 85)
        dec = p.get("decay_ms", 300) / 1000.0
        inharm = p.get("inharmonic", 0)
        for k, f in enumerate(p.get("notes", [523, 659])):
            st = int(sr * gap * k / 1000.0)
            add_tone(st, f, 0.6, dec)
            if inharm:
                add_tone(st, f * 2.76, 0.22, dec * 0.6)
                add_tone(st, f * 5.4, 0.09, dec * 0.35)
            else:
                add_tone(st, f * 2, 0.16, dec * 0.5)

    elif recipe == "alert":
        dec = p.get("decay_ms", 250) / 1000.0
        pulses = max(1, int(p.get("pulses", 1)))
        for k in range(pulses):
            st = int(sr * k * dec * 0.55)
            add_tone(st, p.get("f0", 300), 0.55, dec / pulses)
            add_tone(st, p.get("f1", 600), 0.3 * p.get("square", 0.5), dec / pulses)
            add_noise(st, 0.12, dec / pulses * 0.4, "white", 0.5)

    elif recipe == "sweep":
        f0, f1 = p.get("f0", 400), p.get("f1", 1200)
        noise_amt = p.get("noise", 0.4)
        phase = 0.0
        for i in range(n):
            t = i / float(n)
            if p.get("curve") == "lin":
                f = f0 + (f1 - f0) * t
            else:
                f = f0 * (f1 / f0) ** t
            phase += 2 * math.pi * f / sr
            out[i] = math.sin(phase) * 0.6
        add_noise(0, noise_amt, dur * 0.8, "pink", 0.35)

    elif recipe == "impact":
        dec = p.get("noise_decay_ms", 200) / 1000.0
        add_noise(0, 0.7, dec, "pink", 0.4)
        add_tone(0, p.get("body", 120), 0.5, min(0.25, dec))
        add_tone(0, p.get("rumble", 55), 0.35, min(0.45, dec * 1.6))
        add_noise(0, 0.3, p.get("crack_ms", 12) / 1000.0, "white", 0.7)

    elif recipe == "bed":
        color = p.get("color", "pink")
        lp = p.get("lp", 0.2)
        nb = _noise(rng, n, color, lp)
        swell = p.get("swell_hz", 0.2)
        fade = int(sr * 0.05)
        for i in range(n):
            t = i / sr
            env = 0.75 + 0.25 * math.sin(2 * math.pi * swell * t)
            if i < fade:
                env *= i / fade
            if i > n - fade:
                env *= max(0.0, (n - i) / fade)
            out[i] = nb[i] * env

    elif recipe == "step":
        cnt = max(1, int(p.get("count", 1)))
        for k in range(cnt):
            st = int(sr * k * 0.28)
            add_tone(st, p.get("thump", 120), 0.6, 0.06)
            add_noise(st, 0.45, p.get("noise_decay_ms", 80) / 1000.0,
                      "white", 0.4, p.get("brightness", 0.4))

    elif recipe == "chip":
        note_ms = p.get("note_ms", 60)
        wave_t = p.get("wave", "square")
        for k, f in enumerate(p.get("notes", [880])):
            add_tone(int(sr * k * note_ms / 1000.0), f, 0.5,
                     note_ms / 1000.0 * 0.9, wave_t)

    elif recipe == "call":
        f0, f1 = p.get("f0", 300), p.get("f1", 600)
        form = p.get("formant", 2.1)
        vib = p.get("vibrato_hz", 12)
        for i in range(n):
            t = i / sr
            u = i / float(n)
            f = f0 + (f1 - f0) * math.sin(math.pi * u)
            f *= 1 + 0.05 * math.sin(2 * math.pi * vib * t)
            env = math.sin(math.pi * u) ** 1.5
            out[i] = env * (0.5 * math.sin(2 * math.pi * f * t)
                            + 0.25 * math.sin(2 * math.pi * f * form * t))

    elif recipe == "pluck":
        gap = p.get("note_gap_ms", 110)
        dec = p.get("decay_ms", 400) / 1000.0
        for k, f in enumerate(p.get("notes", [440])):
            st = int(sr * k * gap / 1000.0)
            add_tone(st, f, 0.55, dec)
            add_tone(st, f * 2, 0.18, dec * 0.6)
            add_noise(st, 0.18, 0.012, "white", 0.6)

    elif recipe == "droplet":
        # Water drop: short rising pitch blip + tiny splash, repeated at rate.
        rate = max(1, int(p.get("rate", 4)))
        base = p.get("pitch", 900)
        size = p.get("size", 1.0)
        for k in range(rate):
            st = int(sr * (k + 0.15) / rate * dur)
            if st >= n - 8:
                break
            add_tone(st, base * (1.0 + 0.35 * k / rate), 0.5 * size, 0.03)
            add_tone(st, base * 1.8, 0.15 * size, 0.012)
            add_noise(st, 0.12 * size, 0.02, "white", 0.6)

    elif recipe == "bubble":
        # Rising bubbles: quick upward glides, staggered.
        cnt = max(1, int(p.get("count", 6)))
        f0 = p.get("f0", 300)
        rise = p.get("rise", 2.2)
        for k in range(cnt):
            st = int(sr * k / cnt * dur * 0.85)
            span = min(n - st, int(sr * (0.05 + 0.02 * (k % 3))))
            phase = 0.0
            for j in range(span):
                f = f0 * (1.0 + rise * j / span)
                phase += 2 * math.pi * f / sr
                env = math.sin(math.pi * j / span)
                out[st + j] += 0.4 * env * math.sin(phase)

    elif recipe == "motor":
        # Engine hum: fundamental + harmonics with slow wobble, plus grit.
        f0 = p.get("f0", 80)
        harm = max(1, int(p.get("harmonics", 4)))
        wob = p.get("wobble_hz", 6)
        grit = p.get("grit", 0.15)
        fade = int(sr * 0.04)
        for i in range(n):
            t = i / sr
            f = f0 * (1 + 0.02 * math.sin(2 * math.pi * wob * t))
            s = 0.0
            for h in range(1, harm + 1):
                s += (1.0 / h) * math.sin(2 * math.pi * f * h * t)
            env = min(1.0, i / fade, (n - i) / fade)
            out[i] = env * (0.5 * s / harm + grit * math.sin(2 * math.pi * f * 0.5 * t))

    elif recipe == "gunshot":
        # Transient crack + body thump + tail rumble (no reverb tail sample).
        crack_ms = p.get("crack_ms", 8)
        add_noise(0, 0.9, crack_ms / 1000.0, "white", 0.9)
        add_tone(0, p.get("body", 140), 0.7, 0.05)
        add_noise(int(sr * crack_ms / 1000.0), 0.35,
                  p.get("tail_ms", 180) / 1000.0, "brown", 0.25)
        add_tone(0, p.get("crack_freq", 1800), 0.25, crack_ms / 1000.0 * 1.5)

    elif recipe == "clash":
        # Metal-on-metal: inharmonic partials with fast attack + ringing decay.
        base = p.get("f0", 1200)
        dec = p.get("decay_ms", 220) / 1000.0
        ratios = p.get("ratios", [1.0, 2.76, 5.4, 8.9])
        for r in ratios:
            add_tone(0, base * r, 0.5 / (1 + r * 0.15), dec * (1.0 / (1 + r * 0.3)))
        add_noise(0, 0.35, 0.02, "white", 0.8)
    else:
        raise ValueError("unknown recipe: %s" % recipe)

    return _finalize(out, sr)


def render_wav(entry, path, sr=SR):
    samples = render(entry, sr=sr)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(_to_frames(samples))
    return path


# ---------------------------------------------------------------------------
# Search / CLI
# ---------------------------------------------------------------------------

def load_bank(path=BANK_PATH):
    if not os.path.exists(path):
        return build_bank()
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_bank(path=BANK_PATH):
    bank = build_bank()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(bank, f, ensure_ascii=False, indent=2)
    return bank


def best_match(query, commercial=False, threshold=0.6, bank=None, limit=1):
    """Return (entry, score) or (None, best_score). Same scorer as library.py."""
    sys.path.insert(0, HERE)
    from library import match_library  # noqa: E402
    bank = bank or load_bank()
    pseudo = {"sounds": bank.get("entries", [])}
    entry, score, ranked = match_library(pseudo, query, commercial=commercial,
                                         threshold=threshold)
    if limit <= 1:
        return entry, score
    return [(e, round(s, 3), lic) for e, s, lic, _ in ranked[:limit]]


def cmd_list(args):
    bank = load_bank(args.bank)
    entries = [e for e in bank["entries"]
               if not args.family or e["family"] == args.family]
    if args.json:
        print(json.dumps({"count": len(entries), "families":
                          sorted({e["family"] for e in bank["entries"]}),
                          "entries": entries if args.full else
                          [{"id": e["id"], "family": e["family"],
                            "recipe": e["recipe"], "prompt": e["prompt"]}
                           for e in entries]}, ensure_ascii=False))
    else:
        for e in entries:
            print("%-28s %-11s %-9s %s" %
                  (e["id"], e["family"], e["recipe"], e["prompt"]))
        print("total: %d" % len(entries))


def cmd_search(args):
    hits = best_match(args.query, commercial=args.commercial, threshold=0.0,
                      limit=args.limit)
    print(json.dumps([{"id": e["id"], "score": s, "license": lic,
                       "prompt": e["prompt"]} for e, s, lic in hits],
                     ensure_ascii=False, indent=2))


def cmd_render(args):
    bank = load_bank(args.bank)
    entries = [e for e in bank["entries"]
               if (not args.id or e["id"] == args.id)
               and (not args.family or e["family"] == args.family)]
    if not entries:
        print(json.dumps({"error": "no matching bank entries"}), file=sys.stderr)
        return 1
    if args.id and len(entries) == 1 and args.out and args.out.lower().endswith((".wav", ".ogg", ".mp3")):
        render_wav(entries[0], args.out, sr=args.sr)
        print(json.dumps({"rendered": 1, "file": os.path.abspath(args.out)}))
        return 0
    os.makedirs(args.out, exist_ok=True)
    for e in entries:
        render_wav(e, os.path.join(args.out, e["id"] + ".wav"), sr=args.sr)
    print(json.dumps({"rendered": len(entries), "out": os.path.abspath(args.out),
                      "sr": args.sr}))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Procedural sound bank (list/search/render).")
    ap.add_argument("--bank", default=BANK_PATH, help="Path to procedural_bank.json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    l = sub.add_parser("list", help="List designs")
    l.add_argument("--family", default=None)
    l.add_argument("--json", action="store_true")
    l.add_argument("--full", action="store_true", help="Include params in --json")
    l.set_defaults(func=cmd_list)

    s = sub.add_parser("search", help="Search by intent")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--commercial", action="store_true")
    s.set_defaults(func=cmd_search)

    r = sub.add_parser("render", help="Render designs to WAVs")
    r.add_argument("--out", required=True)
    r.add_argument("--id", default=None)
    r.add_argument("--family", default=None)
    r.add_argument("--sr", type=int, default=SR)
    r.set_defaults(func=cmd_render)

    o = sub.add_parser("render-one", help="Render one design to a file")
    o.add_argument("id")
    o.add_argument("--out", required=True)
    o.add_argument("--sr", type=int, default=SR)
    o.set_defaults(func=lambda a: cmd_render(
        argparse.Namespace(bank=a.bank, id=a.id, family=None,
                           out=a.out, sr=a.sr)))

    args = ap.parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
