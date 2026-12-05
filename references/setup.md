# Setup & Reference

## 1. Library schema (library/index.json)

The bundled `library/index.json` ships with a set of curated **open-source** entries (UI, game,
ambient, animal). Each entry's `file` points at `library/sounds/<id>.wav` and its `source` field
names the upstream CC0/free pack the clip should come from. The `.wav` files are **not** bundled
(binary assets) — download the named packs and drop the files into `library/sounds/` to make the
entries playable. Recommended CC0 / free sources:

- Kenney Interface Sounds & Game Audio — https://kenney.nl/assets (CC0)
- Mixkit Free Sound Effects — https://mixkit.co/free-sound-effects/ (Mixkit license, free)
- freesound.org — check each clip's license (CC0 / CC-BY / CC-BY-NC)
- jsfxr — https://github.com/massivebox/jfxr (procedural, CC0)

```jsonc
{
  "version": 1,
  "sounds": [
    {
      "id": "ui_click_confirm",        // unique id (used in results)
      "file": "sounds/ui_click_confirm.wav", // path relative to index.json
      "sceneTags": ["ui", "click", "confirm"], // exact-match tags (highest weight)
      "keywords": ["click", "tap", "确定"],      // substring/overlap (medium weight)
      "prompt": "a soft UI click confirmation sound", // used if synthesized
      "license": "royalty_free",      // royalty_free | commercial_safe | non_commercial
      "duration": 0.3,
      "priority": 1
    }
  ],
  "embedding_meta": { "model": "all-MiniLM-L6-v2", "dim": 384, "normalized": true }
}
```

`embedding_meta` is written by `build_index.py` (and by the resolver when auto-embedding a
generated clip) so the matching layer knows which model/dimension produced the vectors.

Matching score (recall-oriented, so a precise short query is not punished by long entries):

```
tag_score  = (#query tokens matching a sceneTag, exact or >=4-char substring) / #query tokens
kw_score   = (#query tokens matching a keyword,  exact or >=4-char substring) / #query tokens
coverage   = (#query tokens present in the entry's text) / #query tokens
score      = 0.3 * tag_score + 0.4 * kw_score + 0.3 * coverage
```

The >=4-char guard on substring matching avoids 3-letter false positives (e.g. `ear` vs `hear`).
A request is a **library hit** when `score >= 0.6` AND the license gate passes. Note a strong
keyword/coverage match can clear the threshold even without a tag hit — important for non-English
queries whose tags are in English.

## 2. License gate (the "need copyright -> generate" rule)

| license value       | commercial project? | used in library | used in generation |
|---------------------|---------------------|-----------------|--------------------|
| `royalty_free`      | yes                 | yes             | ElevenLabs (royalty-free plan) |
| `commercial_safe`   | yes                 | yes             | Sonilo (Shutterstock-licensed) |
| `non_commercial`    | **no**              | only if not `--commercial` | open-source local models (cc-by-nc) |

Behavior:
- Non-commercial request → any license qualifies.
- `--commercial` request → only `royalty_free` / `commercial_safe` library entries qualify; otherwise the resolver **falls back to generation** using a commercial provider (Sonilo → ElevenLabs, key-dependent). If neither key is set, it errors with a clear message instead of silently using a non-commercial model.

## 3. Installation

```bash
pip install -r scripts/requirements.txt   # core: requests (library + commercial APIs)

# For open-source local generation (default for non-commercial):
pip install audiocraft torch torchaudio   # plus ffmpeg / libsndfile
```

## 4. Provider selection

| Provider        | Command flag            | Deps                        | License        | API key / env  |
|-----------------|-------------------------|-----------------------------|----------------|----------------|
| LocalAudioGen   | `--provider audiogen`   | audiocraft, torch, torchaudio | cc-by-nc-4.0   | none           |
| ElevenLabs      | `--provider elevenlabs` | stdlib urllib               | royalty_free (paid plan for commercial) | ELEVENLABS_API_KEY |
| Stable Audio    | `--provider stability`  | stdlib urllib               | royalty_free (plan-dependent) | STABILITY_API_KEY |
| Generic HTTP    | `--provider http`       | stdlib urllib               | depends on vendor | SFX_HTTP_URL + config |
| Sonilo          | `--provider sonilo`     | requests                    | commercial_safe | SONILO_API_KEY |
| 芒果灵创 mglc    | `--provider mglc`       | mglc CLI on PATH            | commercial_safe (依套餐) | `MGLC_CMD` |
| AE互联/通用桥接  | `--provider connector`  | connector bridge command    | commercial_safe (依聚合条款) | `CONNECTOR_CMD` |

`--provider auto` (default): library miss → 132-entry procedural bank →
LocalAudioGen (or offline synth) for non-commercial; commercial or `--realistic`
→ first configured connector in the order ElevenLabs / Stability / Sonilo /
HTTP / CLI bridge, with an actionable error if none is configured. See
`references/connectors.md`.

## 4b. Connector / local-CLI bridges (mglc, AE互联)

The `mglc` and `connector` providers shell out to a command you supply, so the exact
subcommand is never hard-coded:

- **芒果灵创 (mglc)**: install the mglc CLI, then set `MGLC_CMD` (default `mglc`). The
  default invocation template is
  `mglc generate --type sfx --prompt "<prompt>" --duration <s> --out <file>`.
  If your mglc version uses different flags, edit `MGLCProvider._CMD` in `generate.py`.
- **AE互联·全网工具**: the Agent normally calls this connector directly (key 托管，不落本地).
  For scripted use, set `CONNECTOR_CMD` to your bridge command. Adjust `ConnectorProvider._CMD`
  to match the bridge's interface.

Both bridges run the command via shell, so only point them at trusted binaries and avoid
untrusted prompt text in shared environments.

## 5b. Semantic (embedding) matching

1. Install: `pip install sentence-transformers`
2. Build embeddings: `python scripts/build_index.py`
   (Chinese-heavy libraries: add `--model paraphrase-multilingual-MiniLM-L12-v2`)
3. Resolve with semantics: `python scripts/resolve.py "a dog barking in the park" --semantic`

When `--semantic` is on, an entry with an `embedding` is a hit when cosine ≥ 0.5 even if the
lexical score is weak (catches synonyms the keyword matcher misses). Entries without
embeddings fall back to the lexical threshold. If sentence-transformers is missing, the mode
silently degrades to pure lexical.

**Self-describing metadata**: `build_index.py` writes an `embedding_meta` block at the top of
`library/index.json` recording the model + dimension used. `match_library()` reads it back, so
you never pass the model name manually, and it drops any entry whose embedding dimension doesn't
match `embedding_meta.dim` (guards against a model switch causing false hits).

**Auto-embed on generate**: when a clip is synthesized and written back, the resolver auto-attaches
its embedding if you ran with `--semantic` *or* the library already has `embedding_meta` (i.e. it's
already semantic-enabled). So generated clips become searchable without a manual `build_index.py`
re-run. Plain lexical runs never load the model.

**Rebuild after a model switch**: `build_index.py` is incremental by default (skips entries whose
embedding already matches the new model's dimension, for fast re-runs). When you change `--model`,
pass `--rebuild-embeddings` to drop ALL stale vectors and recompute from scratch — otherwise old
vectors from the previous model remain embedded and can cause false semantic hits. `resolve.py
--rebuild-embeddings` does the same right after writing back a generated clip (best-effort: if
sentence-transformers is missing it keeps the single-entry auto-embed and reports the skip).

## 5c. Acquiring sample audio (end-to-end demo)

`library/index.json` references `sounds/<id>.wav` files that are **not** shipped (binary assets).
Fill them so `resolve.py` returns playable files:

```bash
# 1) Default: synthetic scene-aware placeholders (click/noise-burst/bell/ambient/animal/buzz; stdlib only, offline, ~instant)
python scripts/download_samples.py

# 2) Verify every index entry has a present, non-trivial file
python scripts/download_samples.py --check      # exits 1 if any missing

# 3) Real CC0 clips via a manifest you curate (uses requests):
#    cc0.json -> {"assets":[{"file":"ui_click_confirm.wav","url":"https://..."}]}
python scripts/download_samples.py --manifest cc0.json

# 4) Or copy a local SFX pack, matched by filename to index entries
python scripts/download_samples.py --ingest ./my_sfx_pack

# 5) Optional synthesis controls: sample rate and per-sample loudness
python scripts/download_samples.py --sr 44100 --loudness 0.5
```

Notes:
- Synthetic placeholders are **not** real SFX — they're distinct per-scene timbres (click / noise-burst / bell / ambient / animal-sweep / buzzer) for testing the pipeline.
  Replace with curated CC0 clips (Kenney CC0, Mixkit, freesound, jsfxr) before shipping.
- `--manifest` and `--ingest` resolve targets exactly like `resolve.py` (relative to `index.json`).
- Direct hotlinking of CC0 hosts is unreliable (many block scripts / require a browser), so the
  bundled default is local synthesis; supply your own verified URLs in the manifest for real audio.


## 5d. Procedural bank (offline middle layer)

`library/procedural_bank.json` holds 132 deterministic designs (UI, chimes,
alerts, transitions, impacts, ambience, footsteps, game, 8-bit, animal,
mechanical foley, plucked notes). No binary audio is shipped: entries are
rendered on demand with the stdlib and cached under `library/bank_cache/`.

```bash
python scripts/procedural_bank.py list --family ui
python scripts/procedural_bank.py search "雨声 环境"
python scripts/procedural_bank.py render --out ./bank_wavs
```

`resolve.py` / `get_sfx.py` use it automatically on a library miss; `--no-bank`
skips it. Bank clips are marked `commercial_safe`.

## 5e. Listening / verification

```bash
python scripts/inspect_audio.py describe clip.wav
python scripts/inspect_audio.py compare a.wav b.wav
python scripts/inspect_audio.py rank ref.wav c1.wav c2.wav
python scripts/inspect_audio.py check clip.wav --lufs -18 --max-tp -1.5
```

Measured features (LUFS, true peak, DC, FFT bands, spectral centroid/flatness,
envelope) replace guessing from filenames. `check` exits 1 on failure.

## 5f. Agent-facing API

```bash
python scripts/mcp_server.py                       # MCP stdio, 136 tools
python scripts/mcp_server.py --http 127.0.0.1:8765 # local JSON-RPC bridge
```

No SDK required. The HTTP server is loopback-only and unauthenticated.

## 5g. Packs, timelines and compliance

```bash
# One intent -> one file (unchanged)
python scripts/get_sfx.py "ui confirm click"

# Many intents -> one pack, with manifest and provenance tags
python scripts/batch_resolve.py --preset mobile_ui --out-dir ./ui_pack --tag
python scripts/batch_resolve.py cues.jsonl --out-dir ./game_pack --commercial

# Several cues on one timeline -> one WAV
python scripts/compose.py design.json --out ./sequence.wav

# Commercial-readiness gate
python scripts/license_audit.py --dir ./ui_pack --delivery-only --strict
```

`batch_resolve.py` accepts txt/json/jsonl/inline queries or `--preset
mobile_ui|game_actions|alerts|ambience`. The pack contains `manifest.csv` and
`batch_report.json`; individual cue failures never abort the rest. `--tag`
writes license/source/id into each file so provenance survives copying.
`compose.py` cue schema is in `references/composition-spec.md`.
`license_audit.py --strict` exits 1 on restricted/unknown licenses, missing
files, or untagged delivery files.

## 5. Usage examples

```bash
# Library hit (non-commercial): returns existing file
python scripts/resolve.py "ui confirm click"

# Commercial request; routes to Sonilo/ElevenLabs if no royalty_free match
python scripts/resolve.py "explosion" --commercial --duration 2

# Force a provider, write to a specific output file
python scripts/resolve.py "rain ambience" --provider sonilo --output out.wav

# Generate but do NOT cache back into the library
python scripts/resolve.py "dog bark" --no-write-back
```

## 6. Self-growing library

Every generated clip is appended to `library/index.json` with scene tags derived from the query, so the next identical request is served from the library. Periodically move generated files into `library/sounds/` and make their `file` paths relative for portability.

## 7. Commercial API details

- **ElevenLabs**: `POST https://api.elevenlabs.io/v1/sound-generation`, body `{text, model_id: eleven_text_to_sound_v2|v3, output_format: mp3_44100_128, prompt_influence: 0.3[, duration_seconds 0.5..30]}`. Check plan terms: free tier is not commercially licensed. Full connector config: `references/connectors.md`.
- **Sonilo**: `POST https://api.sonilo.com/v1/text-to-sfx` (multipart: `prompt`, `duration`, `audio_format`), then `GET /v1/tasks/{task_id}` until `status == succeeded`; download `sfx.url`. Fully Shutterstock-licensed.
