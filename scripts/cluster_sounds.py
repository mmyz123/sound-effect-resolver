#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Acoustic clustering: find near-duplicate / similar / mis-tagged clips in a
collection without listening to everything.

`dedupe.py` fingerprints near-identical copies of the same recording; this tool
goes one step further and groups clips by *acoustic character* — two different
recordings of "a knock" cluster together even with different pitch. That finds:

  - redundant families a library owner might want to trim ("these 8 thuds are
    basically the same"),
  - clips that are probably mis-tagged ("this one tagged 'rain' sits with the
    'bells' cluster"),
  - a quick way to "give me one representative of each family".

Method (no numpy/scipy): downsample each file to a 19-dim feature vector
(5 spectral bands + centroid + flatness + zcr + attack/decay normalized), then
greedy single-link clustering with L1-normalized cosine distance. Deterministic.

    cluster_sounds.py --dir sounds --out clusters.json
    cluster_sounds.py --dir a --dir b --min-similarity 0.85
    cluster_sounds.py --dir sounds --json        # machine-readable

Output per group: members, centroid feature vector, mean pairwise similarity,
and a suggested "keep" (the member closest to the centroid — the most typical
representative). Mis-tag detection: a member whose text tags differ from the
dominant tag of its cluster is flagged.
"""

import argparse
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import inspect_audio as IA  # noqa: E402

BAND_KEYS = ["sub_0_120", "low_120_500", "mid_500_2k", "high_2k_6k", "air_6k_plus"]


def feature_vector(path, ffmpeg="ffmpeg"):
    """Block-normalized feature vector from inspect_audio features.

    Two blocks are built and each normalized to unit length SEPARATELY before
    concatenation:
      [A] spectrum block  (5 bands + centroid + flatness) — the *timbre*
      [B] dynamics block  (crest x2 + attack + decay + duration) — the *gesture*
    Then the dynamics block is promoted (x2.5) — otherwise the 5 band values
    always dominate the cosine and sustained noise beds (rain) join transient
    broadband hits (knock) because their spectra look alike. With block
    normalization, rain-vs-knock differs in B while chime-vs-chime matches in
    both, so the clusters separate correctly.
    """
    f = IA.analyze(path, ffmpeg)
    bands = f.get("bands") or {}

    def norm_b(v):
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    spec = norm_b([bands.get(k, 0.0) for k in BAND_KEYS] +
                  [_norm(f.get("spectral_centroid_hz", 0.0), 0.0, 8000.0),
                   _norm(f.get("spectral_flatness", 0.0), 0.0, 1.0)])
    dyn = norm_b([2.0 * _norm(f.get("crest_factor_db", 0.0), 0.0, 25.0),
                  _norm(f.get("attack_ms", 0.0), 0.0, 200.0),
                  _norm(f.get("decay_ms", 0.0), 0.0, 1500.0),
                  1.5 * _norm(f.get("duration_ms", 0.0), 0.0, 3000.0)])
    v = spec + [2.5 * x for x in dyn]
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v], f


def _norm(x, lo, hi):
    return 0.0 if hi <= lo else max(0.0, min(1.0, (float(x) - lo) / (hi - lo)))


def _cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


def load_items(folders, ffmpeg="ffmpeg"):
    """Return [{path, name, vec, features, tags}] for every audio file."""
    items = []
    for folder in folders:
        folder = os.path.abspath(folder)
        if not os.path.isdir(folder):
            print(json.dumps({"warning": "not a dir: %s" % folder},
                             ensure_ascii=False), file=sys.stderr)
            continue
        for dp, _dn, fn in os.walk(folder):
            for n in sorted(fn):
                if n.lower().endswith((".wav", ".ogg", ".mp3", ".flac")):
                    p = os.path.join(dp, n)
                    try:
                        vec, feats = feature_vector(p, ffmpeg)
                    except Exception as e:  # corrupt file: exclude, don't die
                        print(json.dumps({"warning": "skip %s: %s" % (n, e)},
                                         ensure_ascii=False), file=sys.stderr)
                        continue
                    items.append({"path": p, "name": n, "vec": vec,
                                  "features": feats, "tags": _tags_from_path(n)})
    return items


def _tags_from_path(name):
    base = os.path.splitext(name)[0].lower().replace("_", " ").replace("-", " ")
    # trailing numeric suffixes (_0, _1, copy 2) are sequence markers, not tags
    base = re.sub(r"\b\d+\b", " ", base)
    return set(base.split())


def cluster(items, min_similarity=0.85):
    """Greedy single-link clustering by cosine similarity.

    Deterministic: processes items in sorted order, each item joins the first
    group whose representative is similar enough, else starts a new group.
    """
    groups = []
    for it in items:
        vec = it["vec"]
        placed = False
        for g in groups:
            rep = g["rep"]
            sim = _cosine(rep, vec)
            if sim >= min_similarity:
                g["members"].append(it)
                # update rep as member-weighted mean, then renormalize
                n = len(g["members"])
                rep = [r * (n - 1) / n + v / n for r, v in zip(rep, vec)]
                rn = math.sqrt(sum(x * x for x in rep)) or 1.0
                g["rep"] = [x / rn for x in rep]
                placed = True
                break
        if not placed:
            groups.append({"rep": list(vec), "members": [it]})
    return groups


def mean_pairwise(group):
    """Mean pairwise cosine among members (1 = identical, 0 = orthogonal)."""
    m = group["members"]
    n = len(m)
    if n <= 1:
        return 1.0
    total = 0.0
    cnt = 0
    for i in range(n):
        for j in range(i + 1, n):
            total += _cosine(m[i]["vec"], m[j]["vec"])
            cnt += 1
    return total / max(1, cnt)


def report(folders, min_similarity=0.85, ffmpeg="ffmpeg"):
    items = load_items(folders, ffmpeg)
    groups = cluster(items, min_similarity)

    out_groups = []
    singletons_detail = []
    for gi, g in enumerate(groups, 1):
        members = g["members"]
        if len(members) == 1:
            # A singleton that shares its name with a nearby family is exactly
            # the "impostor" case (a chime named knock_3): surface it rather
            # than silently dropping it.
            m = members[0]
            best_cluster = max(groups, key=lambda gg: _cosine(gg["rep"], m["vec"])
                               if gg is not g else -1.0)
            singletons_detail.append({
                "name": m["name"], "tags": sorted(m["tags"]),
                "closest_group_similarity":
                    round(_cosine(best_cluster["rep"], m["vec"]), 3)
                    if best_cluster is not g else None,
                "suspicious": bool(m["tags"]),
            })
            continue
        sim = mean_pairwise(g)
        # representative = member closest to the group centroid
        rep = min(members, key=lambda m: -_cosine(m["vec"], g["rep"]))
        # dominant tag among members
        tag_count = {}
        for m in members:
            for t in m["tags"]:
                tag_count[t] = tag_count.get(t, 0) + 1
        dominant = max(tag_count.items(), key=lambda kv: kv[1])[0] if tag_count else ""
        flagged = []
        for m in members:
            if m["tags"] and dominant and dominant not in m["tags"]:
                flagged.append({"name": m["name"],
                                "reason": "tags %s vs dominant %r" %
                                          (sorted(m["tags"]), dominant)})
        out_groups.append({
            "group": gi,
            "size": len(members),
            "mean_similarity": round(sim, 3),
            "representative": rep["name"],
            "avg_lufs": round(sum(m["features"].get("lufs") or -20
                                  for m in members) / len(members), 2),
            "members": [m["name"] for m in members],
            "possible_mis_tags": flagged,
            "suggestion": ("merge/trim" if sim > 0.9 else
                           "review family" if sim > min_similarity else "keep"),
        })
    return {
        "files": len(items),
        "groups_found": len(out_groups),
        "min_similarity": min_similarity,
        "groups": out_groups,
        "singletons": len(groups) - len(out_groups),
        "singleton_detail": singletons_detail,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", action="append", default=[], help="audio folder (repeatable)")
    ap.add_argument("--min-similarity", type=float, default=0.85)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", default=None, help="write report JSON here")
    ap.add_argument("--ffmpeg", default="ffmpeg")
    args = ap.parse_args(argv)

    if not args.dir:
        print(json.dumps({"error": "no --dir folders"}), file=sys.stderr)
        return 2

    r = report(args.dir, args.min_similarity, args.ffmpeg)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
    if args.json or args.out:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print("\n=== Acoustic clusters (%d files, sim>=%.2f) ===" %
              (r["files"], r["min_similarity"]))
        for g in r["groups"]:
            print("\n[%d] size=%d sim=%.2f rep=%s suggestion=%s" %
                  (g["group"], g["size"], g["mean_similarity"],
                   g["representative"], g["suggestion"]))
            for m in g["members"]:
                mark = "  *" if m == g["representative"] else "   "
                print("%s %s" % (mark, m))
            if g["possible_mis_tags"]:
                print("    !! possible mis-tags:")
                for f in g["possible_mis_tags"]:
                    print("       - %s (%s)" % (f["name"], f["reason"]))
        print("\n%d singletons" % r["singletons"])
        for sg in r["singleton_detail"]:
            if sg["closest_group_similarity"] is not None and \
                    sg["closest_group_similarity"] >= 0.75:
                print("  [!] %s sits close to a group (sim %.2f) — name/tag "
                      "likely wrong" % (sg["name"], sg["closest_group_similarity"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())