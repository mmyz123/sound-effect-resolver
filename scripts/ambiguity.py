#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ambiguity scoring for natural-language sound intent.

nl_to_seds silently fills unspecified fields with defaults, so a vague request
like "some kind of impact" can produce a confident-looking design that is not
what the user meant. This scores each intent field on how explicitly it was
expressed and returns targeted clarifying questions only for low-confidence
fields. Designed to run BEFORE nl_to_seds.parse.

  python scripts/ambiguity.py score "金属撞击声"
  python scripts/ambiguity.py score "soft click, high pitched, very short" --json

stdlib only.
"""

import argparse
import json
import re
import sys

VAGUE = {
    "en": {"some", "something", "kind", "sort", "maybe", "nice", "good",
           "sound", "noise", "effect", "fx", "thing", "whatever", "like"},
    "zh": {"某个", "某种", "一个", "一些", "大概", "可能", "好听", "那种",
           "声音", "音效", "感觉", "类似", "类似那种", "随便"},
}

# Signals that a dimension was expressed explicitly.
DURATION = re.compile(r"\b(\d+(?:\.\d+)?)\s*(ms|s|sec|second|秒|毫秒)\b|"
                      r"short|long|brief|quick|短|长|急促|拖长", re.I)
PITCH = re.compile(r"\b([A-Ga-g][#b]?\d|\d{2,5}\s*(hz|khz))\b|"
                   r"high|low|pitch|deep|sharp|高|低|尖|沉|音调", re.I)
LOUDNESS = re.compile(r"loud|quiet|soft|hard|强度|大声|小声|轻|重|响", re.I)
MATERIAL = re.compile(r"metal|wood|glass|plastic|cloth|stone|water|paper|"
                      r"金属|木|玻璃|塑料|布|石头|水|纸|铁|钢", re.I)
EMOTION = re.compile(r"happy|sad|scary|tense|calm|comic|喜悦|悲伤|恐怖|紧张|"
                     r"轻松|滑稽|可爱|危险", re.I)

DIMENSIONS = (
    ("material", MATERIAL, "What object/material produces the sound?"),
    ("duration", DURATION, "How long should it be (ms)?"),
    ("pitch", PITCH, "Roughly what pitch or brightness?"),
    ("loudness", LOUDNESS, "How loud relative to other cues?"),
    ("emotion", EMOTION, "What mood should it convey?"),
)


def _tokens(text):
    return set(re.findall(r"[\w]+", (text or "").lower()))


def score(text, lang="auto"):
    toks = _tokens(text)
    all_vague = set(VAGUE["en"]) | set(VAGUE["zh"])
    vague_hits = sorted(toks & all_vague)
    dims = []
    for name, pattern, question in DIMENSIONS:
        explicit = bool(pattern.search(text or ""))
        dims.append({"field": name, "explicit": explicit,
                     "weight": {"material": 0.30, "duration": 0.22,
                                "pitch": 0.18, "loudness": 0.15,
                                "emotion": 0.15}[name],
                     "question": None if explicit else question})
    clarity = round(sum(d["weight"] for d in dims if d["explicit"]), 4)
    vague_penalty = min(0.3, 0.06 * len(vague_hits))
    clarity = round(max(0.0, clarity - vague_penalty), 4)
    if clarity >= 0.7:
        verdict = "CLEAR"
    elif clarity >= 0.4:
        verdict = "CLARIFY_ONE"
    else:
        verdict = "CLARIFY_MANY"
    questions = [d["question"] for d in dims if d["question"]]
    # Only ask up to 3 highest-weight questions to avoid interrogation.
    questions = questions[:3]
    return {
        "ok": True, "text": text, "clarity": clarity, "verdict": verdict,
        "vague_terms": vague_hits, "dimensions": dims,
        "questions": questions, "proceed": verdict == "CLEAR",
        "hint": ("safe to run nl_to_seds" if verdict == "CLEAR" else
                 "ask questions before generating a design"),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("text", nargs="?", default="")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    rep = score(args.text)
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    elif args.json:
        print(text)
    else:
        print("clarity=%.2f verdict=%s" % (rep["clarity"], rep["verdict"]))
        for q in rep["questions"]:
            print("  - " + q)
    return 0


if __name__ == "__main__":
    sys.exit(main())
