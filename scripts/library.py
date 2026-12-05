"""Library loading and scene-based matching for sound effects.

Pure Python, dependency-light. Lexical matching (tag/keyword/token overlap) is
always available and requires no ML dependencies. When `use_semantic=True` and
`build_index.py` has populated each entry's `embedding`, an optional semantic
(cosine) channel is blended in — via sentence-transformers, imported lazily so
the lexical path never requires it.

License gate:
  COMMERCIAL_OK  = {"royalty_free", "commercial_safe"}   # usable in commercial projects
  COMMERCIAL_BAD = {"non_commercial"}                    # research/non-commercial only
"""

import json
import math
import re

COMMERCIAL_OK = {"royalty_free", "commercial_safe"}

# Semantic cosine at/above this counts as a hit even if lexical is weak.
SEMANTIC_THRESHOLD = 0.55

# Lazy-loaded sentence-transformers model (shared across calls in one process).
_ST_MODEL = None


def _tokenize(text: str):
    # keep ascii alnum + CJK; split on everything else
    return [t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", (text or "").lower()) if t]


def load_library(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _entry_text(entry: dict) -> str:
    parts = list(entry.get("sceneTags", []))
    parts += list(entry.get("keywords", []))
    if entry.get("prompt"):
        parts.append(entry["prompt"])
    return " ".join(parts)


def _cosine(a, b) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


def _embed(text: str, model_name: str):
    """Return a normalized embedding for `text`, or None on failure.

    Uses semantic_engine (onnx -> st -> zero-dep hash) so semantic search works
    without sentence-transformers or HuggingFace access.
    """
    try:
        import semantic_engine as SE
        return SE.embed(text)
    except Exception:
        return None


def get_embed_model(library: dict, default: str = "all-MiniLM-L6-v2") -> str:
    """Model name recorded in the library's embedding_meta, or `default`."""
    return (library.get("embedding_meta") or {}).get("model") or default


def embed_entry(entry: dict, model_name: str):
    """Attach an embedding to `entry` in place if sentence-transformers is available.

    Best-effort: returns True on success, False if ST is missing or embedding failed.
    """
    vec = _embed(_entry_text(entry), model_name)
    if vec:
        entry["embedding"] = vec
        return True
    return False


def _lexical_score(query_tokens, entry: dict) -> float:
    tags = [t.lower() for t in entry.get("sceneTags", [])]
    keywords = [k.lower() for k in entry.get("keywords", [])]
    entry_tokens = set(_tokenize(_entry_text(entry)))

    def token_match(tok, pool):
        # exact match, or substring both >= 4 chars (handles ambient/ambience,
        # plural forms). The >=4 guard avoids 3-letter false positives (ear/hear).
        if tok in pool:
            return True
        if len(tok) >= 4:
            for p in pool:
                if len(p) >= 4 and (tok in p or p in tok):
                    return True
        # Chinese compounds do not use spaces: 狗叫 must find a 狗 tag and
        # 下雨 must find 雨. Pure-ASCII 3-letter guards stay in place to avoid
        # ear/hear style false positives.
        if len(tok) >= 2 and re.search(r"[\u4e00-\u9fff]", tok):
            for p in pool:
                if len(p) >= 1 and (tok in p or p in tok):
                    return True
        return False

    n = max(1, len(query_tokens))
    tag_hits = sum(1 for t in query_tokens if token_match(t, tags))
    kw_hits = sum(1 for t in query_tokens if token_match(t, keywords))
    cov = sum(1 for t in query_tokens if t in entry_tokens) / n

    # Recall-oriented: short queries against long entries should not be punished
    # by Jaccard. We score how many query tokens are satisfied (tag / keyword /
    # coverage) so a precise intent reaches threshold without a tag hit.
    tag_score = tag_hits / n
    kw_score = kw_hits / n
    return 0.3 * tag_score + 0.4 * kw_score + 0.3 * cov


def match_library(library: dict, query: str, commercial: bool = False,
                  threshold: float = 0.6, use_semantic: bool = False,
                  model_name: str = "all-MiniLM-L6-v2",
                  query_embedding=None, feedback_scores=None):
    """Return (best_entry, score, ranked).

    best_entry is None when nothing clears the gate. `ranked` is a list of
    (entry, score, license_ok, semantic_hit) sorted by score descending.

    Behavior:
      - use_semantic=False  -> pure lexical (identical to the original behavior).
      - use_semantic=True   -> if query/entry embeddings exist, an entry is a hit
        when cosine >= SEMANTIC_THRESHOLD (lexical still contributes to ranking);
        entries without embeddings fall back to the lexical threshold.
      - If sentence-transformers is missing, use_semantic silently degrades to
        the lexical path.
    """
    q_tokens = _tokenize(query)
    if not q_tokens:
        q_tokens = [query.lower().strip()] or ["_"]

    # Honor the model recorded in the library's embedding_meta (self-describing).
    model_name = get_embed_model(library, model_name)
    meta_dim = (library.get("embedding_meta") or {}).get("dim")

    q_emb = None
    if use_semantic:
        q_emb = query_embedding if query_embedding is not None else _embed(query, model_name)

    ranked = []
    for entry in library.get("sounds", []):
        lex = _lexical_score(q_tokens, entry)
        emb = entry.get("embedding")
        # Drop stale/mismatched embeddings so a dim change can't cause false hits.
        if emb and meta_dim and len(emb) != meta_dim:
            emb = None
        has_sem = q_emb is not None and bool(emb)

        if has_sem:
            sem = _cosine(q_emb, emb)
            # Max-blend, not average: a strong semantic match must not be
            # dragged below threshold by an unlucky lexical miss (CJK
            # inflections like 雨声/下雨 vs a bare 雨 tag score 0 lexically).
            score = max(lex, 0.85 * sem)
            sem_hit = (sem >= SEMANTIC_THRESHOLD) or (lex >= threshold)
        else:
            sem = None
            score = lex
            sem_hit = score >= threshold

        lic = entry.get("license", "non_commercial")
        lic_ok = (not commercial) or (lic in COMMERCIAL_OK)
        ranked.append((entry, score, lic_ok, sem_hit))

    ranked.sort(key=lambda x: x[1], reverse=True)

    # Recorded accept/reject decisions are a bounded nudge, never a new gate:
    # an explicitly rejected entry cannot be pushed above an accepted one by
    # the base scorer alone, and feedback cannot promote a license-blocked hit.
    if feedback_scores:
        try:
            import feedback as FB
            ranked = FB.apply_boost(ranked, feedback_scores)
        except Exception:
            pass

    if not ranked:
        return (None, 0.0, ranked)

    entry, score, lic_ok, sem_hit = ranked[0]
    # Relative dominance: the top entry being clearly ahead of the runner-up is
    # strong evidence of a match even when absolute cosine is modest (e.g.
    # "a dog barking" vs "dog bark" — inflection lowers absolute similarity).
    # Require an absolute floor so weak matches on tiny libraries don't pass.
    runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
    dominates = score >= 0.34 and (score - runner_up) >= 0.15
    gate_pass = sem_hit or dominates
    if (not gate_pass) or (not lic_ok):
        return (None, score, ranked)
    return (entry, score, ranked)
