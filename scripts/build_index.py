#!/usr/bin/env python3
"""Build semantic embeddings for every entry in library/index.json.

Uses sentence-transformers (optional, heavy). Run after curating or generating
new sounds so the resolver's --semantic mode can recall beyond keyword match.

Usage:
  python scripts/build_index.py
  python scripts/build_index.py --model paraphrase-multilingual-MiniLM-L12-v2
  python scripts/build_index.py --rebuild-embeddings   # drop old vectors, recompute all
  python scripts/build_index.py --library path/to/index.json

Note: for libraries with Chinese scene tags/keywords, use the multilingual model
above; the default all-MiniLM-L6-v2 is English-centric but still helps.

By default this is INCREMENTAL: entries whose embedding already matches the model
dimension are skipped (fast re-runs). Use --rebuild-embeddings to clear ALL vectors
and recompute from scratch — required when you switch the embedding model so stale
vectors from the old model don't poison matching.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from library import load_library, _entry_text  # noqa: E402
import semantic_engine as SE  # noqa: E402


def embed_library(library_path, model_name="all-MiniLM-L6-v2", rebuild=False):
    """Embed every sound in `library_path`. Returns (recomputed, skipped, dim).

    Uses semantic_engine (onnx -> st -> zero-dep hash). No HuggingFace access
    required: hash backend is always available; ONNX uses a ModelScope mirror.
    Incremental by default; rebuild=True drops all vectors and recomputes.
    """
    dim = SE.dim()
    backend = SE.backend()
    lib = load_library(library_path)
    sounds = lib.setdefault("sounds", [])
    if not sounds:
        return (0, 0, dim)

    if rebuild:
        dropped = 0
        for s in sounds:
            if s.pop("embedding", None) is not None:
                dropped += 1
        lib.pop("embedding_meta", None)
        print(f"Dropped {dropped} existing embeddings (rebuild requested).")

    recomputed = 0
    skipped = 0
    for s in sounds:
        emb = s.get("embedding")
        if emb is not None and len(emb) == dim and not rebuild:
            skipped += 1
            continue
        text = _entry_text(s)
        vec = SE.embed(text)
        s["embedding"] = vec
        recomputed += 1
        print(f"  embedded {s.get('id')}  ({len(vec)} dims)")

    engine_id = "%s:%s" % (backend, model_name) if backend != "hash" else "hash:sfx-v1"
    lib["embedding_meta"] = {"model": engine_id, "dim": dim, "normalized": True,
                             "backend": backend}
    with open(library_path, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, indent=2)
    return (recomputed, skipped, dim)


def main():
    ap = argparse.ArgumentParser(description="Embed the sound library for semantic search.")
    ap.add_argument("--library", default=os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "library", "index.json"))
    ap.add_argument("--model", default="all-MiniLM-L6-v2",
                    help="sentence-transformers model name")
    ap.add_argument("--rebuild", "--rebuild-embeddings", dest="rebuild", action="store_true",
                    help="Drop ALL existing embeddings first, then recompute everything "
                         "(use after switching models so old vectors don't poison matching)")
    args = ap.parse_args()

    try:
        rec, skip, dim = embed_library(args.library, args.model, args.rebuild)
    except RuntimeError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)

    print(f"OK: {rec} recomputed, {skip} skipped; model {args.model} (dim={dim})")


if __name__ == "__main__":
    main()
