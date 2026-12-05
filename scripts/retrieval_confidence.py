#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Confidence, decision path and semantic cache for retrieval.

Wraps the ranked candidates returned by library.match_library and reports how
much to trust the top hit: absolute score, top1/top2 margin, lexical-vs-semantic
agreement and license filtering. Ambiguous hits are flagged so the caller can
ask a clarifying question instead of silently picking the wrong clip.

A lightweight on-disk cache keyed by a normalised query means the same intent
is resolved once; the cache records the decision path so a cached answer is
auditable rather than opaque.

  python scripts/retrieval_confidence.py assess --candidates ranked.json --query "door slam"
  python scripts/retrieval_confidence.py cache --dir /tmp/cache --query "door slam" --set best.wav

stdlib only.
"""

import argparse
import hashlib
import json
import os
import re
import sys

TOKEN_RE = re.compile(r"[\w]+", re.UNICODE)


def _tokens(text):
    # Treat underscore/hyphen as separators so "metal_hihat" yields "metal".
    normalised = re.sub(r"[_\-]+", " ", (text or "").lower())
    return [t for t in TOKEN_RE.findall(normalised) if len(t) > 1]


def _key(query):
    norm = " ".join(_tokens(query))
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def assess(query, ranked, threshold=0.6, commercial=False, ambiguous_margin=0.12):
    """Assess ranked candidates from match_library.

    ranked entries: (entry, score, license_ok, semantic_hit).
    Returns ok / confidence / verdict / decision path / cache key.
    """
    rows = []
    for cand in ranked or []:
        entry, score, lic_ok, sem_hit = (list(cand) + [False, False, False])[:4]
        rows.append({
            "id": entry.get("id") if isinstance(entry, dict) else str(entry),
            "score": round(float(score), 4),
            "license_ok": bool(lic_ok),
            "semantic_hit": bool(sem_hit),
        })
    rows.sort(key=lambda r: -r["score"])
    eligible = [r for r in rows if r["license_ok"] or not commercial]
    top = eligible[0] if eligible else None
    second = eligible[1] if len(eligible) > 1 else None
    margin = round(top["score"] - second["score"], 4) if top and second else 1.0

    # Agreement: did lexical and semantic channels point at the same winner?
    sem_winners = [r["id"] for r in rows if r["semantic_hit"] and r["score"] > 0]
    agreement = 1.0 if (top and sem_winners and sem_winners[0] == top["id"]) else (
        0.5 if sem_winners else 0.0)

    # Query coverage: how much of the intent text appears in the winner id/tags.
    q_tokens = set(_tokens(query))
    matched = set()
    if top:
        text = (top["id"] or "").lower()
        matched = q_tokens & set(_tokens(text))
    coverage = round(len(matched) / max(1, len(q_tokens)), 4)

    confidence = round(min(1.0, 0.45 * (top["score"] if top else 0.0)
                           + 0.30 * min(1.0, margin / 0.3)
                           + 0.15 * agreement + 0.10 * coverage), 4)
    if not top or top["score"] < threshold:
        verdict = "NO_HIT"
    elif margin < ambiguous_margin or (q_tokens and coverage < 0.2):
        verdict = "AMBIGUOUS"
    else:
        verdict = "CONFIDENT"

    path = ["lexical+semantic ranking"] if any(r["semantic_hit"] for r in rows) \
        else ["lexical ranking"]
    path.append("license filter" if commercial else "license noted")
    path.append("top1/top2 margin=%.3f" % margin)
    path.append("verdict=%s" % verdict)

    return {
        "ok": True, "query": query, "cache_key": _key(query),
        "confidence": confidence, "margin": margin, "verdict": verdict,
        "agreement": agreement, "coverage": coverage,
        "winner": top["id"] if top else None,
        "candidates": eligible[:5], "decision_path": path,
        "clarify": verdict == "AMBIGUOUS",
        "hint": ("Ask which variant is meant: " + ", ".join(
            r["id"] for r in eligible[:2])) if verdict == "AMBIGUOUS" else "",
    }


def cache_get(cache_dir, query):
    path = os.path.join(cache_dir, _key(query) + ".json")
    if not os.path.isfile(path):
        return {"ok": False, "cached": False, "cache_key": _key(query)}
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        doc.update({"ok": True, "cached": True})
        return doc
    except Exception as exc:
        return {"ok": False, "cached": False, "error": str(exc)}


def cache_set(cache_dir, query, value, path=None, decision=None):
    os.makedirs(cache_dir, exist_ok=True)
    doc = {"cache_key": _key(query), "query": query, "value": value,
           "path": os.path.abspath(path) if path else None,
           "decision": decision, "sha256": None}
    if path and os.path.isfile(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        doc["sha256"] = h.hexdigest()
    out = os.path.join(cache_dir, _key(query) + ".json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    return {"ok": True, "cached": True, "cache_key": doc["cache_key"], "file": out}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd")
    a = sub.add_parser("assess")
    a.add_argument("--query", required=True)
    a.add_argument("--candidates", required=True, help="JSON array of ranked entries")
    a.add_argument("--threshold", type=float, default=0.6)
    a.add_argument("--commercial", action="store_true")
    a.add_argument("--out")
    c = sub.add_parser("cache")
    c.add_argument("--dir", required=True)
    c.add_argument("--query", required=True)
    c.add_argument("--get", action="store_true")
    c.add_argument("--set")
    c.add_argument("--path")
    args = ap.parse_args(argv)
    if args.cmd == "assess":
        with open(args.candidates, encoding="utf-8") as f:
            ranked = json.load(f)
        rep = assess(args.query, ranked, args.threshold, args.commercial)
    elif args.cmd == "cache":
        rep = (cache_get(args.dir, args.query) if args.get
               else cache_set(args.dir, args.query, args.set, args.path))
    else:
        ap.print_help()
        return 2
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if getattr(args, "out", None):
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
