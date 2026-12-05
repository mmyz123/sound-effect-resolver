#!/usr/bin/env python3
"""CLI entrypoint: resolve a sound effect by intent.

Library-first, generate-on-miss. Generated clips are written back into the
library index so each scene is synthesized at most once.

Usage:
  python resolve.py "ui confirm click"
  python resolve.py "explosion" --commercial --duration 2
  python resolve.py "rain ambience" --provider sonilo --output out.wav
  python resolve.py "dog bark" --no-write-back
"""

import argparse
import json
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from library import (load_library, match_library, _tokenize,  # noqa: E402
                     embed_entry, get_embed_model)
from generate import get_provider, needs_realistic  # noqa: E402

DEFAULT_LIBRARY = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "library", "index.json"
)

HERE = os.path.dirname(os.path.abspath(__file__))
SMOKE_TEST = os.path.join(HERE, "smoke_test.py")


def slugify(text: str) -> str:
    # Keep CJK: a pure-ASCII regex collapsed "UI 确认 点击" to "ui", so Chinese
    # requirements collided into the same id on write-back.
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", text.lower()).strip("_")
    return s[:60] or "sfx"


def _upsert(library_path, lib, new_entry):
    """Insert/replace one entry by id so repeated misses converge, not bloat."""
    sounds = lib.setdefault("sounds", [])
    existing = next((i for i, s in enumerate(sounds)
                     if s.get("id") == new_entry["id"]), None)
    if existing is None:
        sounds.append(new_entry)
    else:
        sounds[existing] = new_entry
    with open(library_path, "w", encoding="utf-8") as f:
        json.dump(lib, f, ensure_ascii=False, indent=2)


def resolve(query, library_path, commercial, duration, output, provider, no_write_back, semantic=False, rebuild_embeddings=False, sr=22050, loudness=1.0, use_bank=True, realistic=False, use_feedback=True):
    lib = load_library(library_path)
    fb_scores = None
    if use_feedback:
        try:
            import feedback as FB
            fb_scores = FB.scores_for(FB.load(FB.path_for(library_path)), query)
        except Exception:
            fb_scores = None
    entry, score, _ranked = match_library(
        lib, query, commercial=commercial, threshold=0.6, use_semantic=semantic,
        feedback_scores=fb_scores
    )

    if entry is not None:
        lib_dir = os.path.dirname(library_path)
        src = os.path.normpath(os.path.join(lib_dir, entry["file"]))
        if output:
            if os.path.exists(src):
                shutil.copy(src, output)
                result_path = output
            else:
                result_path = src  # template entry; file not yet supplied
        else:
            result_path = src
        return {
            "source": "library",
            "path": os.path.abspath(result_path),
            "score": round(score, 3),
            "license": entry.get("license"),
            "id": entry.get("id"),
            "provider": None,
        }

    # ---- middle layer: 132 deterministic procedural designs ---------------
    # Library miss does not have to mean "call a model". The code-as-assets
    # bank covers broad UI/game/foley/ambient intents offline and license-clean.
    # Once rendered, the clip is cached and written back, so a later identical
    # request becomes a plain library hit. --no-bank skips this layer.
    if use_bank and not realistic:
        try:
            import procedural_bank as PB
            bank_entry, bank_score = PB.best_match(
                query, commercial=commercial, threshold=0.6)
            if bank_entry is not None:
                cache_dir = os.path.join(
                    os.path.dirname(os.path.abspath(library_path)), "bank_cache")
                cached = os.path.join(cache_dir, bank_entry["id"] + ".wav")
                if not os.path.exists(cached) or os.path.getsize(cached) <= 44:
                    PB.render_wav(bank_entry, cached)
                lib_dir = os.path.dirname(library_path)
                if output:
                    shutil.copy(cached, output)
                    result_path = output
                else:
                    result_path = cached
                lic = bank_entry.get("license", "commercial_safe")
                if not no_write_back:
                    tokens = _tokenize(query)
                    _upsert(library_path, lib, {
                        "id": "bank_" + bank_entry["id"],
                        "file": os.path.relpath(os.path.abspath(result_path), lib_dir),
                        "sceneTags": list(bank_entry.get("sceneTags", []))[:12],
                        "keywords": list(bank_entry.get("keywords", [])) + tokens,
                        "prompt": query,
                        "license": lic,
                        "source": "procedural_bank",
                        "bank_id": bank_entry["id"],
                        "duration": bank_entry.get("duration_ms", 500) / 1000.0,
                        "priority": 1,
                    })
                return {
                    "source": "bank",
                    "path": os.path.abspath(result_path),
                    "score": round(bank_score, 3),
                    "license": lic,
                    "id": bank_entry["id"],
                    "provider": None,
                }
        except Exception as e:  # bank is an optimization, never a hard failure
            print(json.dumps({"bank_skipped": str(e)}), file=sys.stderr)

    # ---- fallback: generate ----
    prov = get_provider(provider, commercial=commercial, realistic=realistic)
    paths = prov.generate(query, duration=duration, samples=1, sr=sr, loudness=loudness)
    gen_path = paths[0]

    if output:
        shutil.copy(gen_path, output)
        final_path = output
    else:
        final_path = gen_path

    lic = getattr(prov, "license", None)
    if lic is None:
        lic = ("commercial_safe" if prov.__class__.__name__ == "SoniloProvider"
               else "royalty_free" if prov.__class__.__name__ == "ElevenLabsProvider"
               else "non_commercial")

    if not no_write_back:
        tokens = _tokenize(query)
        new_entry = {
            "id": slugify(query),
            "file": os.path.relpath(os.path.abspath(final_path), os.path.dirname(library_path)),
            "sceneTags": tokens[:8],
            "keywords": tokens,
            "prompt": query,
            "license": lic,
            "duration": duration,
            "priority": 1,
        }

        # Auto-embed so the clip is semantically searchable without a manual
        # build_index.py re-run. Only when the user is in semantic mode or the
        # library is already semantic-enabled (avoids loading ST on plain runs).
        want_embed = semantic or bool(lib.get("embedding_meta"))
        if want_embed:
            try:
                model_name = get_embed_model(lib)
                if embed_entry(new_entry, model_name):
                    if "embedding_meta" not in lib:
                        lib["embedding_meta"] = {
                            "model": model_name,
                            "dim": len(new_entry["embedding"]),
                            "normalized": True,
                        }
            except Exception:
                pass  # embedding is best-effort; lexical search still works

        _upsert(library_path, lib, new_entry)

        # Optional: rebuild ALL embeddings from scratch after writing back, so the
        # semantic index stays consistent (e.g. after a model switch). Best-effort:
        # if sentence-transformers is missing we keep the per-entry auto-embed only.
        if rebuild_embeddings and want_embed:
            try:
                import build_index
                model_name = get_embed_model(lib)
                rec, skip, dim = build_index.embed_library(
                    library_path, model_name, rebuild=True
                )
                print(json.dumps({"rebuilt_embeddings": {"recomputed": rec,
                                                         "skipped": skip,
                                                         "dim": dim}}), file=sys.stderr)
            except Exception as e:
                print(json.dumps({"rebuild_embeddings_error": str(e)}), file=sys.stderr)

    return {
        "source": "generated",
        "path": os.path.abspath(final_path),
        "score": None,
        "license": lic,
        "provider": prov.__class__.__name__,
    }


def main():
    ap = argparse.ArgumentParser(description="Resolve a sound effect by intent.")
    ap.add_argument("query", nargs="?",
                    help="Scene/intent description, e.g. 'ui confirm click'. "
                         "Omit when running --smoke.")
    ap.add_argument("--library", default=DEFAULT_LIBRARY, help="Path to library/index.json")
    ap.add_argument("--commercial", action="store_true", help="Enforce commercial-safe license gate")
    ap.add_argument("--duration", type=float, default=5.0, help="Generation duration in seconds")
    ap.add_argument("--sr", type=int, default=22050, help="Output sample rate in Hz (offline synth only)")
    ap.add_argument("--loudness", type=float, default=1.0, help="Synthesis gain 0.0-2.0 (offline synth only)")
    ap.add_argument("--output", default=None, help="Copy result to this file path")
    ap.add_argument("--provider", default="auto",
                    choices=["auto", "audiogen", "local", "elevenlabs", "sonilo",
                             "stability", "stable-audio", "http", "connector-http",
                             "mglc", "connector", "ae-connect", "aeconnect",
                             "offline", "synthetic"],
                    help="Force a generation provider (only used on miss)")
    ap.add_argument("--semantic", action="store_true",
                    help="Use semantic (embedding) matching; requires running build_index.py first")
    ap.add_argument("--no-write-back", action="store_true",
                    help="Do not add the generated clip back into the library")
    ap.add_argument("--rebuild-embeddings", action="store_true",
                    help="After writing back, drop all vectors and re-embed the whole "
                         "library from scratch (use after switching embedding models)")
    ap.add_argument("--no-bank", action="store_true",
                    help="Skip the 132-entry procedural design bank and go straight "
                         "from library miss to generation")
    ap.add_argument("--realistic", action="store_true",
                    help="Require real-world audio (voice/field recording/cinematic foley). "
                         "Routes to a configured API/connector and fails loudly if none")
    ap.add_argument("--no-realistic", action="store_true",
                    help="Disable automatic realistic-cue detection")
    ap.add_argument("--smoke", action="store_true",
                    help="Run the offline smoke-test suite (scripts/smoke_test.py) and exit")
    ap.add_argument("--accept", metavar="ID", default=None,
                    help="Record that ID satisfied this query (relevance feedback)")
    ap.add_argument("--reject", metavar="ID", default=None,
                    help="Record that ID did NOT satisfy this query")
    ap.add_argument("--no-feedback", action="store_true",
                    help="Ignore recorded feedback for this resolution")
    args = ap.parse_args()

    if args.smoke:
        import subprocess
        print("Running offline smoke test suite (scripts/smoke_test.py)...", flush=True)
        rc = subprocess.run([sys.executable, SMOKE_TEST]).returncode
        sys.exit(rc)

    if not args.query:
        ap.error("query is required unless --smoke is given")

    try:
        result = resolve(args.query, args.library, args.commercial,
                        args.duration, args.output, args.provider, args.no_write_back,
                        semantic=args.semantic, rebuild_embeddings=args.rebuild_embeddings,
                        sr=args.sr, loudness=args.loudness, use_bank=not args.no_bank,
                        realistic=args.realistic or
                        (needs_realistic(args.query) and not args.no_realistic),
                        use_feedback=not args.no_feedback)
        verdict = "accept" if args.accept else "reject" if args.reject else None
        chosen = args.accept or args.reject
        if verdict:
            import feedback as FB
            result["feedback"] = FB.record(FB.path_for(args.library), args.query,
                                           chosen, verdict)
    except Exception as e:  # surface clear errors for the calling agent
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        sys.exit(1)

    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
