#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Relevance feedback: learn which library entry actually satisfied a query.

The scorer is deterministic and intent-based, but two sounds can score close.
When an agent or user accepts one (or rejects another), that decision is worth
more than another synonym tweak. Feedback is stored next to the library and
applied as a bounded nudge to future identical or token-identical queries.

  python scripts/feedback.py accept "ui click" ui_click_confirm
  python scripts/feedback.py reject "ui click" ui_error_buzz
  python scripts/feedback.py stats
  python scripts/feedback.py reset --yes

The file is pure JSON and can be deleted on its own — no global state.
"""

import argparse
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import resolve as R  # noqa: E402
import library as L  # noqa: E402

FEEDBACK_NAME = "feedback.json"
MAX_EVENTS = 500
BOOST = 0.18          # per net accept, on the 0..1 match score
MAX_NET = 3           # clamp so one entry cannot dominate forever


def path_for(library_path=None):
    library_path = library_path or R.DEFAULT_LIBRARY
    return os.path.join(os.path.dirname(os.path.abspath(library_path)),
                        FEEDBACK_NAME)


def load(path=None):
    p = path or path_for()
    if not os.path.isfile(p):
        return {"version": 1, "events": [], "scores": {}}
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        d.setdefault("events", [])
        d.setdefault("scores", {})
        return d
    except Exception:
        return {"version": 1, "events": [], "scores": {}}


def save(data, path=None):
    p = path or path_for()
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return p


def normalize_query(query):
    """Token-sorted key: 'ui click' == 'click ui', CJK preserved."""
    return " ".join(sorted(L._tokenize(query))) or (query or "").lower().strip()


def record(path, query, entry_id, verdict="accept", weight=1.0):
    if verdict not in ("accept", "reject"):
        raise ValueError("verdict must be accept or reject")
    data = load(path)
    key = normalize_query(query)
    delta = weight if verdict == "accept" else -weight
    per_query = data["scores"].setdefault(key, {})
    net = max(-MAX_NET, min(MAX_NET, float(per_query.get(entry_id, 0)) + delta))
    per_query[entry_id] = round(net, 3)
    data["events"].append({"query": query, "key": key, "id": entry_id,
                           "verdict": verdict, "weight": weight})
    if len(data["events"]) > MAX_EVENTS:
        data["events"] = data["events"][-MAX_EVENTS:]
    save(data, path)
    return {"query": query, "key": key, "id": entry_id,
            "verdict": verdict, "net": net}


def scores_for(data, query):
    if not data:
        return None
    raw = data.get("scores", {}).get(normalize_query(query))
    if not raw:
        return None
    return {k: float(v) for k, v in raw.items() if abs(float(v)) > 1e-9}


def apply_boost(ranked, scores):
    """Return re-ranked (entry, score, license_ok, semantic_hit) tuples."""
    if not scores:
        return ranked
    out = []
    for e, s, lic, hit in ranked:
        nudge = BOOST * scores.get(e.get("id"), 0.0)
        out.append((e, max(0.0, min(1.0, s + nudge)), lic, hit))
    out.sort(key=lambda x: x[1], reverse=True)
    return out


def stats(path=None):
    data = load(path)
    verdicts = Counter(e["verdict"] for e in data["events"])
    return {"file": path or path_for(), "events": len(data["events"]),
            "by_verdict": dict(verdicts), "query_keys": len(data["scores"]),
            "top": [{"query": k, "entries": v}
                    for k, v in sorted(data["scores"].items(),
                                       key=lambda x: -sum(abs(z) for z in x[1].values()))[:10]]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("accept", "reject"):
        p = sub.add_parser(name)
        p.add_argument("query")
        p.add_argument("entry_id")
        p.add_argument("--weight", type=float, default=1.0)
        p.add_argument("--library", default=R.DEFAULT_LIBRARY)
    st = sub.add_parser("stats")
    st.add_argument("--library", default=R.DEFAULT_LIBRARY)
    rs = sub.add_parser("reset")
    rs.add_argument("--yes", action="store_true")
    rs.add_argument("--library", default=R.DEFAULT_LIBRARY)
    a = ap.parse_args(argv)
    path = path_for(a.library)
    try:
        if a.cmd in ("accept", "reject"):
            out = record(path, a.query, a.entry_id, a.cmd, a.weight)
        elif a.cmd == "stats":
            out = stats(path)
        else:
            if not a.yes:
                print(json.dumps({"ok": False, "error": "pass --yes to reset"}))
                return 1
            if os.path.exists(path):
                os.remove(path)
            out = {"reset": True, "file": path}
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1
    out["ok"] = True
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
