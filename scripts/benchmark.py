#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Measure retrieval quality instead of claiming it.

A small, fixed golden set of intents (English, Chinese, paraphrases) plus a
rejection set is replayed against the library scorer and the procedural bank
in lexical and semantic modes. The report is reproducible: no model training,
no randomness, no network.

  python scripts/benchmark.py
  python scripts/benchmark.py --md bench.md
  python scripts/benchmark.py --json

Metrics: top-1 accuracy, top-3 hit rate, MRR, nDCG@3, and false-accept rate
on nonsense queries. Use it before/after changing the scorer or synonyms so a
"improvement" cannot quietly regress Chinese intents or false positives.
"""

import argparse
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import library as L  # noqa: E402
import procedural_bank as PB  # noqa: E402
import resolve as R  # noqa: E402
import semantic_engine as SE  # noqa: E402

GOLDEN = [
    ("ui confirm click", "ui_click_confirm"),
    ("确定按钮 点击", "ui_click_confirm"),
    ("error buzz", "ui_error_buzz"),
    ("错误提示音", "ui_error_buzz"),
    ("notification chime", "ui_notification"),
    ("通知铃声", "ui_notification"),
    ("success fanfare", "ui_success"),
    ("rain ambience", "ambient_rain"),
    ("雨声 环境", "ambient_rain"),
    ("wind blowing", "ambient_wind"),
    ("fire crackling", "ambient_fire"),
    ("dog barking", "animal_dog_bark"),
    ("狗叫", "animal_dog_bark"),
    ("cat meow", "animal_cat_meow"),
    ("explosion boom", "impact_explosion"),
    ("hit impact", "impact_hit"),
    ("coin pickup", "game_coin"),
    ("jump sound", "game_jump"),
    ("laser zap", "game_laser"),
    ("power up", "game_powerup"),
    ("typing keys", "ui_typing"),
    ("toggle switch", "ui_toggle"),
    ("button hover", "ui_hover"),
]

BANK_GOLDEN = [
    ("ui confirm click", "ui_click_confirm"),
    ("error buzz", "ui_error_buzz"),
    ("rain ambience", "ambient_rain"),
    ("dog bark", "call_dog"),
    ("explosion", "battle_explode_grenade"),
    ("coin pickup", "ui_coin"),
    ("footsteps", "step_concrete"),
    ("laser zap", "game_laser"),
    ("bubble", "water_bubble_tiny"),
    ("droplet", "water_drip_metal_tiny"),
    ("car engine", "vehicle_car_idle"),
    ("gunshot", "battle_pistol_single"),
]

REJECTS = ["zzz qqq meaningless", "asdfghjkl random", "完全无关的词语 98765"]


def _metrics(cases, rank_fn):
    """cases: [(query, expected_id)]; rank_fn(q) -> list of ids, best first."""
    n = len(cases)
    top1 = top3 = 0
    rr = ndcg = 0.0
    failures = []
    for q, exp in cases:
        ids = rank_fn(q)[:3]
        if ids and ids[0] == exp:
            top1 += 1
        if exp in ids:
            top3 += 1
        rank = ids.index(exp) + 1 if exp in ids else None
        rr += 1.0 / rank if rank else 0.0
        if rank:
            ndcg += 1.0 / math.log2(rank + 1)
        else:
            failures.append({"query": q, "expected": exp, "got": ids})
    return {
        "cases": n, "top1": round(top1 / float(n), 4),
        "top3": round(top3 / float(n), 4),
        "mrr": round(rr / n, 4), "ndcg3": round(ndcg / n, 4),
        "failures": failures,
    }


def run(library_path=None, bank_path=None):
    lib = L.load_library(library_path or R.DEFAULT_LIBRARY)
    bank = PB.load_bank(bank_path or PB.BANK_PATH)
    # Exclude procedural-bank write-back entries: they are derived from the
    # bank and re-added to index.json by resolve/orchestrate at runtime, so
    # including them makes the benchmark corpus drift between runs and the
    # golden-set numbers jitter across executions. The bank channel below
    # already measures bank retrieval directly with its own golden set.
    lib = json.loads(json.dumps(lib))
    lib["sounds"] = [e for e in lib.get("sounds", [])
                     if e.get("source") != "procedural_bank"]
    sem = json.loads(json.dumps(lib))  # detached copy for the semantic channel
    for e in sem.get("sounds", []):
        e["embedding"] = SE.embed(L._entry_text(e))
    sem["embedding_meta"] = {"model": "hash:sfx-v1", "dim": SE.dim(),
                             "normalized": True}

    def lib_ranker(d, semantic):
        def rank(q):
            _e, _s, ranked = L.match_library(d, q, threshold=0.6,
                                             use_semantic=semantic)
            return [x[0].get("id") for x in ranked]
        return rank

    def bank_rank(q):
        e, _s = PB.best_match(q, threshold=0.6, bank=bank)
        return [e["id"]] if e else []

    def rejection(mode):
        accepted = []
        for q in REJECTS:
            if mode == "bank":
                e, _s = PB.best_match(q, threshold=0.6, bank=bank)
                if e:
                    accepted.append({"query": q, "got": e["id"]})
            else:
                e, _s, _r = L.match_library(
                    sem if mode == "semantic" else lib, q, threshold=0.6,
                    use_semantic=(mode == "semantic"))
                if e:
                    accepted.append({"query": q, "got": e["id"]})
        return {"cases": len(REJECTS), "false_accepts": len(accepted),
                "false_accept_rate": round(len(accepted) / float(len(REJECTS)), 4),
                "accepted": accepted}

    return {
        "library_lexical": _metrics(GOLDEN, lib_ranker(lib, False)),
        "library_semantic": _metrics(GOLDEN, lib_ranker(sem, True)),
        "bank": _metrics(BANK_GOLDEN, bank_rank),
        "rejection": {m: rejection(m) for m in ("lexical", "semantic", "bank")},
        "config": {"library": library_path or R.DEFAULT_LIBRARY,
                   "bank": bank_path or PB.BANK_PATH,
                   "golden_cases": len(GOLDEN), "bank_cases": len(BANK_GOLDEN),
                   "embedding_backend": SE.info()["backend"]},
    }


def to_markdown(r):
    lines = ["# Retrieval benchmark", "",
             "Metric | Library lexical | Library semantic | Procedural bank",
             "|---|---:|---:|---:|"]
    keys = [("library_lexical", "Lexical"), ("library_semantic", "Semantic"),
            ("bank", "Bank")]
    for metric, label in (("top1", "Top-1 accuracy"), ("top3", "Top-3 hit rate"),
                          ("mrr", "MRR"), ("ndcg3", "nDCG@3")):
        vals = [r[k][metric] for k, _ in keys]
        lines.append("%s | %.3f | %.3f | %.3f" % (label, *vals))
    lines += ["", "## Rejection set", ""]
    for mode, d in r["rejection"].items():
        lines.append("- %s: %d/%d false accepts" %
                     (mode, d["false_accepts"], d["cases"]))
    lines += ["", "## Failures", ""]
    for k, _label in keys:
        f = r[k]["failures"]
        lines.append("- %s: %d" % (k, len(f)))
        for x in f:
            lines.append("  - `%s` expected `%s`, got `%s`" %
                         (x["query"], x["expected"], ",".join(x["got"]) or "none"))
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library")
    ap.add_argument("--bank")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--md", help="write a markdown report")
    a = ap.parse_args(argv)
    try:
        r = run(a.library, a.bank)
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    if a.md:
        with open(a.md, "w", encoding="utf-8") as f:
            f.write(to_markdown(r))
    if a.json:
        r["ok"] = True
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(to_markdown(r))
        if a.md:
            print("Wrote %s" % a.md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
