#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""From a product's event/UI list to a concrete sound-effect coverage plan.

Answers "what sounds should this app/game have, what do I already have, and
what exactly is missing" — then emits SEDS-ready drafts for the gaps so the
existing synthesis chain can produce them. No other sound tool plans coverage.

Input: a JSON list of items, each with a name/prompt, or a game-events design
(events[]), or a plain text file with one requirement per line.

Commands:
  plan   ITEMS.json --library library/index.json [--bank library/procedural_bank.json]
         --out plan.json [--seds-out gaps_seds.json] [--min-score 0.25]
  table  plan.json --out coverage.csv
  example
"""
import argparse
import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# Canonical requirement families with the words that trigger them.
FAMILIES = {
    "ui_confirm": (["confirm", "ok", "success", "save", "done", "确定", "确认", "成功", "保存"],
                   "short bright chime, two ascending notes, 180ms, -16 LUFS"),
    "ui_cancel": (["cancel", "back", "dismiss", "取消", "返回", "关闭"],
                  "short soft descending click, 120ms, -20 LUFS"),
    "ui_error": (["error", "fail", "invalid", "denied", "错误", "失败", "警告"],
                 "buzzy low double beep, 320ms, -18 LUFS"),
    "ui_tap": (["tap", "click", "press", "wheel", "toggle", "点击", "开关"],
               "crisp short click, 45ms, -22 LUFS"),
    "ui_delete": (["delete", "remove", "trash", "删除", "移除"],
                  "downward filtered sweep, 200ms, -19 LUFS"),
    "alert_timer": (["timer", "reminder", "alarm", "计时", "提醒", "闹钟"],
                    "three-note bell sequence, 600ms, -16 LUFS"),
    "progress_step": (["step", "progress", "advance", "步骤", "进度"],
                      "soft tick with light pitch rise, 80ms, -22 LUFS"),
    "ambience_rain": (["rain", "雨"], "steady rain bed with sparse drips, loopable, -22 LUFS"),
    "ambience_wind": (["wind", "风"], "soft wind bed with slow gusts, loopable, -24 LUFS"),
    "footstep": (["footstep", "walk", "脚步", "走路"],
                 "gravel footstep, 140ms, -18 LUFS"),
    "impact": (["hit", "impact", "explosion", "撞击", "爆炸"],
               "low thump with noisy transient, 400ms, -12 LUFS"),
    "door": (["door", "门"], "wooden door creak then soft thud, 700ms, -18 LUFS"),
    "notification": (["notification", "ping", "消息", "通知"],
                     "clear two-tone chime, 350ms, -17 LUFS"),
}


def _classify(text):
    low = str(text).lower()
    hits = []
    for fam, (words, _) in FAMILIES.items():
        if any(w in low for w in words):
            hits.append(fam)
    return hits or ["ui_tap"]


def _items_from(doc):
    if isinstance(doc, dict):
        doc = doc.get("items") or doc.get("events") or []
    out = []
    for i, it in enumerate(doc):
        if isinstance(it, str):
            out.append({"id": "req_%02d" % i, "name": it, "prompt": it})
        else:
            out.append({"id": it.get("id") or "req_%02d" % i,
                        "name": it.get("name") or it.get("id") or "",
                        "prompt": it.get("prompt") or it.get("description") or
                                  it.get("name") or ""})
    return out


def _load_index(path):
    if not path or not os.path.isfile(path):
        return []
    doc = json.load(open(path, encoding="utf-8"))
    rows = doc.get("sounds", []) if isinstance(doc, dict) else doc
    out = []
    for e in rows:
        tags = e.get("tags") or []
        text = " ".join([str(e.get("id", "")), str(e.get("description", "")),
                         " ".join(str(t) for t in tags)]).lower()
        out.append({"id": e.get("id"), "path": e.get("path"),
                    "license": e.get("license", "unknown"), "text": text})
    return out


def _load_bank(path):
    if not path or not os.path.isfile(path):
        return []
    doc = json.load(open(path, encoding="utf-8"))
    rows = doc.get("entries") or doc.get("sounds") or \
           doc.get("sounds", []) if isinstance(doc, dict) else doc
    if isinstance(rows, dict):
        rows = list(rows.values())
    out = []
    for e in rows:
        if not isinstance(e, dict):
            continue
        out.append({"id": e.get("id") or e.get("name"),
                    "text": " ".join([str(e.get("id", "")), str(e.get("name", "")),
                                      " ".join(str(t) for t in (e.get("tags") or []))]).lower()})
    return out


def _score(text, corpus):
    tokens = set(re.findall(r"[a-z0-9\u4e00-\u9fff]+", text.lower()))
    if not tokens:
        return 0.0, None
    best, best_id = 0.0, None
    for row in corpus:
        hay = row["text"]
        hit = sum(1 for t in tokens if t in hay)
        s = hit / float(len(tokens))
        if s > best:
            best, best_id = s, row["id"]
    return round(best, 3), best_id


def plan(items, library=None, bank=None, min_score=0.25):
    lib = _load_index(library)
    bk = _load_bank(bank)
    rows = []
    for it in _items_from(items):
        fams = _classify(it["prompt"])
        candidates = []
        for fam in fams:
            words, spec = FAMILIES[fam]
            query = " ".join(words[:3]) + " " + it["prompt"]
            ls, lid = _score(query, lib)
            bs, bid = _score(query, bk)
            candidates.append({"family": fam, "library_score": ls,
                               "library_match": lid, "bank_score": bs,
                               "bank_match": bid, "suggested_spec": spec})
        candidates.sort(key=lambda c: max(c["library_score"], c["bank_score"]), reverse=True)
        best = candidates[0]
        covered = max(best["library_score"], best["bank_score"]) >= min_score
        source = ("library" if best["library_score"] >= best["bank_score"] else "bank") \
                 if covered else "gap"
        rows.append({"id": it["id"], "name": it["name"], "prompt": it["prompt"],
                     "families": fams, "covered": covered, "source": source,
                     "best_match": best["library_match"] if source == "library"
                                   else best["bank_match"] if source == "bank" else None,
                     "score": max(best["library_score"], best["bank_score"]),
                     "candidates": candidates})
    gaps = [r for r in rows if not r["covered"]]
    return {"ok": True, "items": len(rows), "covered": len(rows) - len(gaps),
            "gaps": len(gaps),
            "coverage_percent": round(100.0 * (len(rows) - len(gaps)) / max(1, len(rows)), 1),
            "rows": rows,
            "gap_ids": [r["id"] for r in gaps],
            "library_entries": len(lib), "bank_entries": len(bk)}


def to_seds(plan_doc, module="coverage_gaps", platform="mobile"):
    entries = []
    for row in plan_doc["rows"]:
        if row["covered"]:
            continue
        fam = row["families"][0]
        spec = FAMILIES[fam][1]
        entries.append({"id": row["id"], "prompt": spec,
                        "description": "gap from requirement: " + str(row["prompt"]),
                        "family": fam,
                        "duration_ms": 250, "lufs": -18.0, "true_peak_dbtp": -1.5})
    return {"schema": "seds/v1", "module": module, "platform": platform,
            "sound_count": len(entries), "sounds": entries,
            "note": "draft specs; refine via nl_to_seds.py before synthesis"}


def write_table(plan_doc, path):
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "name", "families", "covered", "source", "score", "best_match"])
        for r in plan_doc["rows"]:
            w.writerow([r["id"], r["name"], " ".join(r["families"]),
                        r["covered"], r["source"], r["score"], r["best_match"] or ""])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("items")
    p.add_argument("--library", default=None)
    p.add_argument("--bank", default=None)
    p.add_argument("--out", required=True)
    p.add_argument("--seds-out", default=None)
    p.add_argument("--min-score", type=float, default=0.25)
    p = sub.add_parser("table")
    p.add_argument("plan"); p.add_argument("--out", required=True)
    sub.add_parser("example")
    a = ap.parse_args(argv)
    if a.cmd == "example":
        out = {"ok": True, "example": [
            {"id": "ui_save", "name": "Save button", "prompt": "confirm save success"},
            {"id": "ui_delete", "name": "Delete button", "prompt": "delete item"},
            {"id": "rain_ambience", "name": "Rain", "prompt": "rain ambience loop"}]}
    elif a.cmd == "table":
        doc = json.load(open(a.plan, encoding="utf-8"))
        write_table(doc, a.out)
        out = {"ok": True, "file": os.path.abspath(a.out), "rows": len(doc["rows"])}
    else:
        items = json.load(open(a.items, encoding="utf-8"))
        out = plan(items, a.library, a.bank, a.min_score)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
        if a.seds_out:
            doc = to_seds(out)
            with open(a.seds_out, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
            out["seds_out"] = os.path.abspath(a.seds_out)
            out["seds_entries"] = doc["sound_count"]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
