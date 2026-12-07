---
name: sound-effect-resolver
description: Resolve an Agent's sound-effect need by first picking from a tagged local sound library (by scene/semantic match), falling back to generative synthesis only when the library has no match or the required license is unavailable, and — for precise specs — rendering parameter-exact audio from a SEDS design document. Use when an Agent, game, app, or UI needs a sound effect "by intent" (e.g. "confirm click", "error buzz", "explosion", "rain ambience") or must turn a design doc (note names, durations in ms, LUFS / true-peak targets) into ready-to-ship WAV/OGG audio. Supports a commercial/non-commercial license gate, per-entry dispatch to exact synthesizers (wood/glass partials, glide, bell), EBU R128 loudness normalization and multi-format export. Also derives deterministic variation packs, seamless ambience loops, perceptual duplicate detection, auto-tagging of imported clips, relevance-feedback re-ranking, engine-ready export profiles (Unity/Unreal/FMOD/Wwise/web/mobile), reproducible retrieval benchmarks, pack-level QA with non-destructive repair, multi-layer composite sound design, binaural 3D placement, shoebox-room convolution reverb, transient/timecode detection, BWF broadcast metadata, granular texture synthesis, installation self-checks, audio-query retrieval, scene-to-stems assembly, platform loudness targets, video-event alignment, conservative repair, dialogue ducking, multichannel beds, bandwidth extension, blind A/B review and parallel batching, game-event state machines, versioned project workspaces with undo, signed delivery manifests, audible-fault diagnosis, Reaper/timeline integration, licence-checked evaluation corpora, material-driven foley, animated spatial paths, occlusion and room-zone transitions, beat-grid/MIDI/cue-sheet export, declarative DSP chains, cached workspace builds, acoustic auto-organising, objective A/B metrics, one-command release gates, offline audition browsing, library consistency linting, persistent audio-query indexing, script-to-foley planning, portable naming, incremental delivery packs, reference-based provenance watermarks, RBJ EQ design, GCC-PHAT alignment, dynamic processing, external IR import and batch acoustic statistics. Generation is optional and lightweight by default (offline stdlib synth); heavier providers (Meta AudioGen via audiocraft, cc-by-nc; Sonilo/ElevenLabs for commercial) are opt-in. Library hits and generated clips are cached back so each scene is resolved once.
---

# Sound Effect Resolver

Hybrid "library-first, generate-on-miss" sound selection for agents and apps. The library is a self-growing cache: anything synthesized is written back with scene tags, so coverage improves over time and the expensive generation layer is hit at most once per scene.

## When to use

- An Agent must pick a sound by **intent** ("notification chime", "boss hit", "UI confirm") instead of a fixed filename.
- You want a **copyright gate**: prefer `royalty_free` / `commercial_safe` assets; only synthesize when the library lacks a license-appropriate match.
- You want to **avoid API cost/latency** by reusing a curated clip library, while keeping generation as a safety net.

## Core workflow

1. **Load** `library/index.json` (see `references/setup.md` for schema).
2. **Match** the request against each entry using `match_library()`:
   - Default: tag/keyword/lexical scoring (no ML deps).
   - `--semantic`: blends in a cosine channel via `semantic_engine.py` with
     three automatic backends — ONNX (ModelScope mirror, no HF), legacy
     sentence-transformers, or a **zero-dependency 256-dim hash embedding with
     SFX synonyms** (default, always available). Run `scripts/build_index.py`
     first. See `references/semantic-alternatives.md`.
   - An optional license gate applies for `--commercial`.
3. **Hit** (gate passes) → return the library file. Done.
4. **Library miss → procedural bank**: before calling any model, search the
   260-entry code-as-assets catalog (`library/procedural_bank.json`) with the
   same scorer; render the best match locally, cache it under
   `library/bank_cache/`, and write it back with `source: "procedural_bank"`.
   Deterministic, offline, commercial-safe. Skip with `--no-bank`.
5. **Bank miss → generate** via a provider selected by `get_provider()`:
   - non-commercial → **LocalAudioGen** (open-source, free, no API key). If
     `audiocraft`/`torch` is not installed, `--provider auto` transparently
     falls back to the **offline stdlib synthesizer** so generation still works
     (zero extra deps). Force it with `--provider offline`.
   - commercial → **Sonilo** / **ElevenLabs** (API key), or a connector bridge
     (**芒果灵创 mglc** / **AE互联**) configured via env (`MGLC_CMD` / `CONNECTOR_CMD`)
6. **Write back** the generated clip + scene tags into `library/index.json` so the next identical request is a library hit. Re-run `build_index.py` to embed new clips for semantic search. Pass `--rebuild-embeddings` after a generate to drop all vectors and re-embed the whole library from scratch (use after switching embedding models).

Real-world requests (voice, rain on a metal roof, cinematic foley) are detected
automatically and routed to a configured connector; with no key configured the
resolver **fails loudly** instead of returning a procedural stand-in. See
`references/connectors.md` and `--realistic` below.

## Design-document path (SEDS → audio, precise synthesis)

The library-first / generate-on-miss flow above is for **vague intent** ("give me
a confirm click"). When you have a **precise spec** — exact note names, durations
in ms, LUFS targets, true-peak ceilings (a `SOUND_SPECS.md`-style design doc, or a
SEDS JSON produced by a dev agent per `references/agent-input-spec.md`) — do NOT
use text-to-audio generation: diffusion models cannot hit deterministic pitches /
timings / LUFS. Use the **parameter-exact synthesizer** instead. This is the path
that produced the shipped `multi_timer` (24) and `sound_expansion` (12) packs.

```bash
# 0) Preflight BEFORE synthesis: catch duplicate ids, bad enums, unparseable
#    pitch, envelope/duration conflicts. Exit 0 = valid, 1 = errors, 2 = IO.
python scripts/validate_seds.py designs/multi_timer_seds.json
python scripts/validate_seds.py my_design.json --json --strict   # machine-readable

# 1) One command: read a SEDS JSON, dispatch each entry to the right engine,
#    write master/ (24-bit WAV) + delivery/ (OGG if >120ms else WAV16) + android_raw/
python scripts/synth_seds.py designs/multi_timer_seds.json --out ./out

#    Add --verify: re-measure every master with ffmpeg (true BS.1770) and write
#    verification.csv with target vs measured LUFS / drift / PASS-FAIL. For
#    sub-400ms ticks (where loudnorm reports -inf) a K-weighted RMS fallback
#    is used. This is the delivery gate — the built-in estimator can drift.
python scripts/synth_seds.py designs/multi_timer_seds.json --out ./out --verify

# Batch from a plain spec table (list of entries) or a different design
python scripts/synth_seds.py my_design.json --out ./out --no-android-raw

# Incremental: only entries whose spec/output shape changed are re-rendered.
# Fingerprints + rendered values live in <out>/.synth_cache.json.
python scripts/synth_seds.py my_design.json --out ./out --incremental
python scripts/synth_seds.py my_design.json --out ./out --incremental --force
```

`validate_seds.py` uses `jsonschema` when installed but falls back to built-in
checks when it isn't, so it works on a bare install. Its semantic layer catches
the failures that shape validation cannot: duplicate/malformed `id`, `pitch`
tokens that would silently fall back to 440 Hz, envelope segments or explicit
onset notes beyond `duration_ms`, and entries with no dispatchable engine.

`synth_seds.py` auto-dispatches per entry: `kind` in {glide,airflow,bell,struck}
→ `synth_expansion` (strict peak/DC/5ms-tail); otherwise `synth_multitimer`
(wood/glass inharmonic partials, T60 decay, mallet noise, room reverb, note
sequences parsed from `notes`). Both honor mono/48k + K-weighted LUFS + true-peak.

The LUFS estimator implements **ITU-R BS.1770-4** (two fixed biquad stages +
400 ms gated blocks + absolute/relative gating), matching ffmpeg to ~0.03 dB on
audible clips. Sub-400 ms clips are measured over their actual samples rather
than zero-padded (zero padding reads ~5 dB low). `--verify` still re-measures
with ffmpeg before delivery; a known-unreachable spec (e.g. a long decay that
cannot reach its LUFS target under the peak ceiling) is reported as FAIL rather
than silently passed.

Two engines can also be run directly when you only need one flavour:
`python scripts/synth_multitimer.py --seds X.json --out DIR` and
`python scripts/synth_expansion.py --seds X.json --out DIR`. `synth_specs.py`
reproduces the original fixed 24-sound `SOUND_SPECS` set (`--out DIR`).

## Post-processing (loudness + formats)

```bash
# Two-pass EBU R128 normalize (measured, accurate) to a target LUFS / true-peak
python scripts/audio_post.py normalize in.wav --lufs -16 --tp -1.5

# Export to ogg/mp3/flac, optionally normalizing first; batch a whole folder
python scripts/audio_post.py convert in.wav --to ogg --normalize --lufs -16
python scripts/audio_post.py convert ./master --to mp3 --out ./delivery

# Stamp provenance into a delivered clip (stream copy, no re-encode)
python scripts/audio_post.py tag clip.ogg --license commercial_safe \
       --source procedural_bank --id ui_click_confirm
python scripts/audio_post.py tag ./delivery --license commercial_safe --source kenney
```

`tag` writes `license/source/id` into `comment` and `description`, so a clip can
still be audited after it leaves the library. Directory mode tags files in place.

Requires `ffmpeg` on PATH (or `--ffmpeg`). Use this when the synth's own LUFS
estimate drifts, to unify a mixed set to one loudness, or to ship non-WAV formats.

## Packs, timelines and compliance

Four workflow-level additions for "I need a set, not one file":

```bash
# Batch-resolve requirements into a folder with manifest.csv + batch_report.json
python scripts/batch_resolve.py --preset mobile_ui --out-dir ./ui_pack --tag
python scripts/batch_resolve.py cues.jsonl --out-dir ./game_pack --commercial
python scripts/batch_resolve.py "ui click" "error buzz" --out-dir ./mini_pack

# Place several sounds on one timeline (offset / gain / fade / repeat) -> one WAV
python scripts/compose.py design.json --out ./timer_done.wav --lufs -16

# Audit license + provenance (library and/or a delivered pack)
python scripts/license_audit.py
python scripts/license_audit.py --dir ./ui_pack --delivery-only --strict
```

`batch_resolve.py` accepts `.txt` (one query per line, `#` comments), `.jsonl`,
`.json` (a list of strings or `{query, id}` objects), inline queries and the
built-in presets `mobile_ui / game_actions / alerts / ambience`. Each cue goes
through the same library → bank → generation path as `resolve.py`; failures are
recorded per row instead of aborting the pack. `--tag` stamps provenance into
every delivered file.

`compose.py` takes a design with `cues` (`source` = `file|bank|library|query`,
plus `at_ms`, `gain_db`, `fade_in_ms`, `fade_out_ms`, `repeat`, `gap_ms`). Rendering
is deterministic and peaks are capped instead of hard-clipped. It can also build
a timeline straight from subtitles:

```bash
python scripts/compose.py --srt subs.srt --source bank --out foley.wav
python scripts/compose.py --vtt subs.vtt --source query --out foley.wav
python scripts/compose.py --csv cues.csv --source bank --out foley.wav
```

SRT/VTT/CSV subtitle lines become cues at their start times; the end time sets
the duration for `source=query`. See `references/composition-spec.md`.

`license_audit.py` classifies every license as `OK / RESTRICTED / UNKNOWN`,
flags missing sources, synthetic placeholders and missing files, and checks that
delivered audio has embedded metadata matching the manifest. `--delivery-only`
ignores library placeholders when you only care about the outgoing pack;
`--strict` exits 1 on any blocking issue so it can gate a build.

## Delivery intelligence: variations, loops, dedupe, auto-tags, feedback, engine export

Six zero-model tools take a finished sound from "one clip" to "a shippable set".
Full details and thresholds are in `references/delivery-workflows.md`.

```bash
# N deterministic game-audio takes from one source (pitch/tempo/EQ/gain), measured
python scripts/variation.py click.wav --out ./click_vars --count 8 --seed 7

# Seamless ambience loop: auto seam search + adaptive crossfade + seam quality
python scripts/loopify.py rain.wav --out rain_loop.wav --crossfade 300

# Perceptual duplicate detection (gain-invariant landmark hashes)
python scripts/dedupe.py compare a.wav b.wav
python scripts/dedupe.py scan --dir ./new_pack --recursive

# Infer scene tags from the audio itself; register a pack into the library
python scripts/auto_tag.py --scan-dir ./new_pack --apply --license commercial_safe

# Teach the matcher which clip actually worked for a query
python scripts/feedback.py accept "ui click" ui_click_confirm
python scripts/resolve.py "ui click" --accept ui_click_confirm

# Engine-ready export: formats, sample rates, naming conventions + manifest
python scripts/export_profiles.py --dir ./ui_pack --out ./ship --profile all
```

`variation.py` preserves duration while shifting pitch and records every
parameter plus measured LUFS/quality in `variations.csv`; the same seed yields
byte-identical WAVs. `loopify.py` scores a seam by level + spectrum + waveform
correlation (not correlation alone, which misjudges noise) and picks equal-power
or equal-gain crossfade accordingly, warning when no clean seam exists.
`dedupe.py` catches re-ingested, gain-changed and trimmed copies.
`auto_tag.py` is dry-run until `--apply` with an explicit license, and refuses
duplicates. `feedback.py` stores `library/feedback.json` — deleting that one
file resets learning; feedback is a bounded ranking nudge, never a license-gate
bypass. `export_profiles.py` ships unity / unreal / fmod / wwise / web / mobile
folder trees with `export_manifest.csv`.

## Measurable quality gates: benchmark, pack QA, layer stacks

Details in `references/quality-gates.md`.

```bash
# Replay a fixed EN/CN golden set: top-1, top-3, MRR, nDCG@3, false accepts
python scripts/benchmark.py --md bench.md

# Pack-level consistency gate + non-destructive repair
python scripts/pack_qa.py --dir ./ui_pack --strict
python scripts/pack_qa.py --dir ./ui_pack --fix --fix-dir ./ui_pack_fixed --target-lufs -18

# Composite SFX: simultaneous layers, per-layer gain/pan/EQ/offset, shared bus
python scripts/layer_stack.py design.json --out boss_hit.wav
```

`benchmark.py` is the regression net for scorer/synonym/bank changes: no
randomness, no network, and a nonsense rejection set so "better recall" cannot
silently become "accepts gibberish". `pack_qa.py` finds the one clip in twenty
that breaks a delivery (loudness outlier, true peak, DC, near-silence, sample
rate) and `--fix` writes normalized copies elsewhere without touching sources.
`layer_stack.py` covers the other half of sound design — several sources at one
moment with individual gain/pan/EQ and a shared compressor/limiter/loudness bus.

Short clips (<400 ms) now normalize accurately: `audio_post.normalize()` falls
back to 48 kHz K-weighted short LUFS with a peak-capped, self-correcting gain
instead of feeding `-inf` into two-pass loudnorm. Mono analysis also uses
amplitude-preserving downmixing so correlated stereo layers are not falsely
flagged as clipped.

## Listening, quality scoring and natural-language offsets

`inspect_audio.py` gives an agent measurable ears plus a **0–10 quality score**
(`quality_score()`: technical health, loudness sweet spot, dynamics, spectrum,
length). `describe` and `check` include it; `rank` blends 70% similarity + 30%
quality so a broken-but-similar clip loses; `pick` selects the best-sounding
file with no reference.

`alter_audio.py` applies **deterministic DSP offsets** from plain language —
the zero-model counterpart to diffusion prompts like "make it brighter":

```bash
python scripts/alter_audio.py in.wav "更亮 更长 更柔和" --out out.wav
python scripts/alter_audio.py in.wav --darker --longer --amount 1.3 --lufs -18 --out out.wav
python scripts/inspect_audio.py pick cand1.wav cand2.wav cand3.wav    # best by quality
```

Offsets map to fixed ffmpeg filters (highshelf/lowshelf/lowpass/aecho/atempo);
results are byte-reproducible and the tool returns before/after features plus
quality scores. For **real-world recordings** (rain on a metal roof, cinematic
foley) use the connectors instead — these offsets shape existing sounds, they
don't invent new ones.

## Semantic search & generation without HuggingFace

Both originally-blocked capabilities now have working alternatives; details in
`references/semantic-alternatives.md`:

- **Semantic retrieval** — `semantic_engine.py` auto-selects ONNX (ModelScope
  mirror, `pip install onnxruntime tokenizers` optional) → sentence-transformers
  → a zero-dependency hash embedding. `--semantic` works out of the box with
  no model download; cross-lingual CJK↔English intents verified.
  `python scripts/fetch_semantic_model.py` pulls the optional ONNX model from
  ModelScope (domestic, no proxy).
- **Audio diffusion** — real recorder-quality generation routes to domestic
  connectors (可灵 Kling via `SFX_HTTP_*`, or ElevenLabs/Stability), configured
  with env vars and failing loudly without a key. Deterministic "prompt →
  sound" for UI/game/foley uses `alter_audio.py` + SEDS synthesis instead.

## Acquiring sample audio (end-to-end demo)

`library/index.json` references `sounds/<id>.wav` files that are **not** shipped (binary assets). To make the pipeline playable end-to-end, run:

```bash
# Default: generate scene-appropriate procedural placeholders (stdlib only, offline)
python scripts/download_samples.py

# Verify every index entry has a file present (>1KB)
python scripts/download_samples.py --check

# Real CC0 clips: download from a manifest of URLs you curate
python scripts/download_samples.py --manifest cc0.json

# Or copy a local SFX pack, matched by filename to index entries
python scripts/download_samples.py --ingest ./my_sfx_pack

# Optional synthesis controls (sample rate / per-sample loudness)
python scripts/download_samples.py --sr 44100 --loudness 0.5
```

Synthetic placeholders are only for pipeline testing — replace them with curated CC0 clips before shipping. See `references/setup.md` §5c. The offline timbres are now scene-shaped (pink-noise beds for rain/wind/fire, inharmonic bell partials, filtered transients) and RMS/peak normalized to a ~3 dB loudness band with DC removed, so they are usable for prototypes rather than jarring hiss/sine sweeps.

## Procedural design bank (260 offline designs)

The middle layer between 18 curated recordings and a generative model. Each
entry is a recipe + parameters, rendered deterministically to a 22.05 kHz WAV
with the stdlib only; the shipped catalog is `library/procedural_bank.json`
(UI, chimes, alerts, whooshes, impacts, ambience, footsteps, game actions,
8-bit, animal-ish calls, mechanical foley, plucked notes — plus 44 water,
33 vehicle, 30 battle and expanded timer/voice-prompt designs). 15 recipes
including `droplet/bubble/motor/gunshot/clash`.

```bash
python scripts/procedural_bank.py list
python scripts/procedural_bank.py search "雨声 环境" --limit 5
python scripts/procedural_bank.py render --out ./bank_wavs --family ui
python scripts/procedural_bank.py render-one ambient_rain --out rain.wav
```

`resolve.py` and `get_sfx.py` query the bank automatically on a library miss
(`--no-bank` disables it). Bank renders are commercial-safe and byte-identical
across runs; only genuinely unnatural requirements reach the generation layer.

## Listening / acoustic verification (no ML models)

Give an agent ears: measure audio instead of trusting a filename or a text
description. `describe` reports LUFS, true peak, peak/RMS/crest, DC, attack and
decay, FFT spectral centroid/flatness/band energy, plus quality flags
(`CLIPPING`, `DC_OFFSET`, `NEAR_SILENCE`, `TOO_SHORT`, `VERY_LOUD`).
`compare` says which file is louder/brighter/noisier/longer and returns a
similarity score; `rank` picks the candidate closest to a reference.

```bash
python scripts/inspect_audio.py describe out.wav
python scripts/inspect_audio.py compare a.wav b.wav
python scripts/inspect_audio.py rank reference.wav cand1.wav cand2.wav --limit 3
python scripts/inspect_audio.py check out.wav --lufs -18 --tol 1.5 --max-tp -1.5
```

`check` exits non-zero on a failed delivery gate, so it can be used in CI.

## Delivering a whole pack: NL→SEDS, audition page, one-command pipeline

Three new capabilities target "many sounds, one deliverable" workflows:

**1) Natural language → SEDS design (`nl_to_seds.py`)** — the synthesis chain
requires structured JSON, but people say "一个短促嘈杂的错误音". This parser
extracts pitch sequence (`C5 E5 G5`), timbre (木质/玻璃/sine/bell…), kind
(glide/airflow/struck), contour (上行/下行), duration (`400ms/0.8s/短`),
loudness (`-16LUFS/响亮/柔和`), intent & license from mixed Chinese/English,
and emits a valid SEDS document:

```bash
python scripts/nl_to_seds.py "上升木质三连音 C5 E5 G5 400ms -16LUFS 商用" --out design.json
python scripts/nl_to_seds.py "error buzz 150ms 短促" "玻璃铃音 上行 0.8s 混响" --probe
# pipe straight into the synthesis chain:
python scripts/synth_seds.py design.json --out out
```

Deterministic (same text → same entry), offline, validated against the same
schema as hand-written SEDS. Use when an agent needs audio from a spoken
description without hand-authoring JSON.

**2) Offline audition page (`html_preview.py`)** — shipping a pack means someone
has to listen. This builds a self-contained HTML page, one row per clip: a real
waveform (downsampled from decoded PCM), the 48-bin spectrum, measured
LUFS/duration/quality badges + warnings, and an <audio> player. Fully offline;
audio referenced by relative path; `--data-waveform` also exports the
measurements as JSON for other tools.

```bash
python scripts/html_preview.py --dir out/qa_fixed --out preview.html --title "UI Kit"
python scripts/html_preview.py --dir a --dir b --data-waveform waves.json ...
```

**3) One-command pipeline (`orchestrate.py`)** — resolve (library→bank→generation)
→ QA gate (optional non-destructive repair) → audition page → engine export,
as a single deterministic workflow with a JSON report:

```bash
python scripts/orchestrate.py "ui click confirm" "error buzz" "coin pickup" \
    --preset mobile_ui --out packs/ui --qa --fix --strict --preview \
    --profiles unity,web --target-lufs -18
python scripts/orchestrate.py --seds designs/multi_timer_seds.json \
    --out packs/timers --qa --preview
```

`--qa --fix --strict` fails (exit 2) only on real blocking issues; TP-compliant
clips whose crest physically caps loudness are reported as non-blocking
`LOUDNESS_CAP`, never as silent passes or permanent failures.

## Families, transmission character, clustering, spectrogram PNGs

Four tools cover the sound-design "finishing" layer that one-shot clips don't:

**SFX families (`sfx_family.py`)** — one recipe + parameter axes expand into a
whole family of sounds (8 enemy hits, a 3-step alarm ladder), deterministically
rendered and measured. A `pitch` axis acts as a *multiplier* on the recipe's
real frequency parameter (verified per recipe — e.g. `impact` reads `body`,
not `freq`); axes not read by the recipe are flagged loudly instead of silently
producing identical members:

```bash
python scripts/sfx_family.py --recipe impact --base '{"body":120,"rumble":55}' \
    --axis pitch:0.8:1.6:3 --axis rumble:40:80:2 --family enemy_hits \
    --base-id hit --render --render-dir out/family
```

**Transmission character (`transmit.py`)** — make a clip sound like it's coming
through a phone line, AM radio, tinny speaker, lo-fi tape, or megaphone.
Bandpass + compression + deterministic noise floor + resample round-trip; the
output loudness auto-matches the source (the filter chains drop ~15 dB raw):

```bash
python scripts/transmit.py in.wav --preset phone --out phone.wav
python scripts/transmit.py in.wav --preset radio --lufs -18 --out radio.wav
```

**Acoustic clustering (`cluster_sounds.py`)** — group a folder by acoustic
character (block-normalized spectrum + dynamics features), not by filename:
finds near-duplicate families to trim, surfaces singletons sitting close to a
group (the classic mis-titled impostor), and suggests one representative per
family:

```bash
python scripts/cluster_sounds.py --dir sounds --out clusters.json
```

**Spectrogram / waveform PNG (`spectrogram.py`)** — export a publication-ready
image for reports, docs and QA panels, with palettes and an optional title:

```bash
python scripts/spectrogram.py in.wav --out spec.png --palette viridis
python scripts/spectrogram.py in.wav --out wave.png --type waveform --title "Laser 700ms"
```

## Spatial placement, room acoustics, transients, BWF metadata

Six more finishing tools close the gap between "a correct clip" and "a clip
placed in a scene and documented for delivery". All are deterministic and
numpy-only; details, cue tables and parameter trade-offs are in
`references/pro-audio-tools.md`.

```bash
# Binaural placement: azimuth -90=left, +90=right, >90=behind; distance in metres
python scripts/spatialize.py place click.wav --out click_left.wav \
    --azimuth -60 --elevation 15 --distance 2 --room small
python scripts/spatialize.py sweep steps.wav --out-dir sweep --steps 7
python scripts/spatialize.py report click.wav --azimuth 170

# Shoebox-room IR + convolution (bathroom/small/studio/hall/church/tunnel/basement)
python scripts/reverb_room.py rir --room hall --out hall_ir.wav
python scripts/reverb_room.py apply dry.wav --out wet.wav --room small --wet 0.25

# Spectral-flux onset detection -> timecodes, SRT, or compose.py cues
python scripts/onset_detect.py scene.wav --srt foley.srt
python scripts/onset_detect.py scene.wav --cues cues.json --cue-query footstep
python scripts/compose.py cues.json --out footsteps.wav

# Broadcast WAV metadata: bext + full sfxp provenance, no re-encode
python scripts/bwf_meta.py write clip.wav --description "UI confirm" \
    --source procedural_bank --id ui_click --license commercial_safe --out clip_bwf.wav
python scripts/bwf_meta.py audit ./delivery --strict

# Deterministic granular stretch / pitch shift / texture cloud
python scripts/granular.py stretch hit.wav --out slow.wav --factor 1.5
python scripts/granular.py cloud leaf.wav --out bed.wav --duration 8 --spread 7 --seed 3

# Installation self-check (exit 0 = core ready; reports exact repair commands)
python scripts/doctor.py
```

`spatialize.py` goes beyond stereo pan: interaural delay/level, pinna
resonance, front/back notch, distance attenuation, air absorption and early
reflections are all reported numerically. `reverb_room.py` keeps the full
decay tail instead of truncating to the input length. `onset_detect.py` only
fires on rising energy, so one impact gets one marker and a waveform's ending
does not become a fake foley cue. `bwf_meta.py` writes the standard `bext`
chunk in place while keeping the complete license/source/id in a four-byte
`sfxp` chunk; `audit --strict` can gate a delivery. `doctor.py` checks runtime,
ffmpeg, optional backends, library/bank integrity and every script's syntax.

## Workflow extensions: search by sound, scenes, compliance, review

The workflow-extension tools close the loop from a requirement to an audited,
reviewable pack. They reuse the library, bank, resolver and renderer; details and limits
are in `references/workflow-extensions.md`; project, integrity and integration tools are in `references/project-and-integrations.md`; motion, rhythm, chain and gate tools are in `references/motion-timeline-and-gates.md`; library hygiene, planning, provenance and validation tools are in `references/library-and-validation.md`.

```bash
# Find by acoustic similarity, not only by keywords
python scripts/audio_search.py query ref.wav --library --limit 5
python scripts/audio_search.py query ref.wav --bank

# Scene description -> stems + mixed bus
python scripts/soundscape.py "雨夜 小巷 脚步" --out ./alley --duration 8
python scripts/soundscape.py "forest birds wind" --dry-run

# Real platform targets and a strict delivery gate
python scripts/platform_targets.py normalize clip.wav --out yt.wav --target youtube
python scripts/platform_targets.py audit ./delivery --target game --strict

# Picture -> foley timecodes -> compose.py
python scripts/video_align.py clip.mp4 --cues cues.json --cue-query footstep

# Repair / ducking / spatial formats / bandwidth extension
python scripts/audio_repair.py bad.wav --out clean.wav --dc --declip --denoise
python scripts/ducking.py voice.wav music.wav --out-dir ./ducked
python scripts/ambisonic.py s.wav --out foa.wav --format foa --azimuth 45
python scripts/bandwidth_extend.py narrow.wav --out wide.wav --mode spectral

# Review and scale
python scripts/blind_test.py --a ./take_a --b ./take_b --out ab.html --seed 7
python scripts/i18n_intents.py "クリック音が欲しい"
python scripts/parallel_batch.py queries.txt --out ./pack --workers 4
python scripts/voice_to_sfx.py "rain on a metal roof" --out rain.wav --realistic
```

`audio_search.py` explains each match (spectrum, brightness, noise/texture,
transient, attack) instead of returning an opaque score. `soundscape.py` writes
`design.json`, `mix.wav`, per-layer stems and a report; unknown scene words are
ignored rather than guessed. `platform_targets.py` provides named LUFS/TP
presets and a capped second normalization pass for short clips. `video_align.py`
detects cuts and impacts for foley placement. `audio_repair.py`, `ducking.py`
and `bandwidth_extend.py` are explicitly labelled prototypes/heuristics: they
are inspectable and offline, not trained restorers or VADs. `blind_test.py`
keeps the A/B identity key in a separate file so the page stays genuinely
blind; `parallel_batch.py` avoids index write-back races and preserves original
query order. `voice_to_sfx.py --realistic` fails loudly when no connector is
configured instead of substituting a procedural stand-in.

## MCP / HTTP API for other agents

Expose one hundred and thirty-eight tools (`list_sounds`, `resolve_sound`, `inspect_audio`,
`check_audio`, `validate_seds`, `synthesize_seds`, `postprocess`, `convert_format`,
`compose_audio`, `batch_resolve`, `license_audit`, `library_stats`,
`alter_audio`, `semantic_info`, `make_variations`, `make_loop`,
`fingerprint_compare`, `auto_tag`, `feedback`, `export_profiles`,
`pack_qa`, `benchmark`, `layer_stack`, `nl_to_seds`, `html_preview`,
`sfx_family`, `transmit`, `cluster_sounds`, `spectrogram`, `spatialize`,
`reverb`, `detect_onsets`, `bwf_meta`, `doctor`, `granular`, `audio_search`,
`soundscape`, `platform_targets`, `video_align`, `audio_repair`, `ducking`,
`ambisonic`, `bandwidth_extend`, `blind_test`, `i18n_intents`, `parallel_batch`,
`voice_to_sfx`, `game_events`, `sfx_cli`, `project_workspace`, `package_sign`, `diagnose`, `reaper_export`, `timeline_editor`, `reference_match`, `import_library`, `provider_bridge`, `benchmark_corpus`, `foley_materials`, `motion_path`, `occlusion`, `reverb_zone`, `beat_grid`, `midi_export`, `chain`, `project_build`, `auto_organize`, `cue_sheet`, `release_gate`, `ab_metrics`, `library_browser`, `library_lint`, `search_index`, `script_to_foley`, `filename_normalize`, `pack_delta`, `qa_report`, `audio_watermark`, `eq_designer`, `phase_align`, `dynamic_range`, `ir_import`, `audio_stats`, `hrtf`, `robust_watermark`,
`ambience_long`, `daw_export`, `contract_test`, `audibility`, `sfx_bom`,
`capsule`, `semantic_diff`, `coverage_planner`, `fault_injection`,
`accessibility`, `collision_analysis`, `sonic_map`, `size_optimizer`,
`discriminability`, `spectrum_allocator`, `spatial_verify`, `memory_budget`,
`device_response`, `describe_sfx`, `gain_staging`, `scorecard`,
`artifact_detector`, `changelog`, `variation_audit`, `voice_scheduler`,
`transient_fidelity`, `headroom_planner`, `caption_timing`, `pan_law`,
`loudness_drift`, `room_from_reference`, `sample_accuracy`, `phase_coherence`,
`bark_mask_budget`, `trigger_rate_limit`, `exposure_dose`, `quality_badge`,
`retrieval_confidence`, `index_maintenance`, `ambiguity`, `synthesizability`,
`variation_constraints`, `layer_alignment`, `spatial_ci`, `reverb_calibration`,
`gate_profiles`, `watermark_fec`, `ab_confidence`, `benchmark_strata`,
`score_explain`, `artifact_calibration`, `measured_data`, `open_console`) over MCP
JSON-RPC stdio or a loopback HTTP bridge. No SDK or extra package is required.

```bash
python scripts/mcp_server.py                       # MCP stdio
python scripts/mcp_server.py --http 127.0.0.1:8765 # GET /health, POST /
```

The HTTP server has no authentication — keep it bound to loopback.

## Conversational use (get_sfx.py)

The drop-in front-end for "give me a sound by requirement". It runs the same
library-first / generate-on-miss logic as `resolve.py` but **delivers a WAV file
into a directory** instead of only printing a JSON path. The curated library is
NOT grown by default (pass `--write-back` to cache synthesized clips). Use this
when an Agent or you just want a ready-to-use file in a project.

```bash
# Library hit -> copies the clip into ./sfx/<slug>.wav
python scripts/get_sfx.py "ui confirm click"

# Commercial gate + longer clip
python scripts/get_sfx.py "explosion boom" --commercial --duration 2

# Deliver into a project asset folder; force the offline synthesizer
python scripts/get_sfx.py "rain ambience" --out-dir assets/sfx
python scripts/get_sfx.py "dog bark" --provider offline --out-dir ./sfx

# Control generated-clip output: sample rate / loudness (offline synth only)
python scripts/get_sfx.py "explosion boom" --out-dir assets/sfx --sr 44100 --loudness 1.5
```

Output is a JSON summary on stdout with `delivered_to`, `source`, `license`,
`provider`, and a `note` about whether the clip is a curated library asset or a
synthesized placeholder.

## CLI

```bash
# Library hit (non-commercial): returns existing file
python scripts/resolve.py "ui confirm click"

# Commercial request: only royalty_free / commercial_safe assets qualify,
# otherwise routes to a commercial provider
python scripts/resolve.py "explosion" --commercial --duration 2

# Explicit provider / output path / skip write-back
python scripts/resolve.py "rain ambience" --provider sonilo --output out.wav
python scripts/resolve.py "dog bark" --no-write-back

# Semantic matching (after `python scripts/build_index.py`)
python scripts/resolve.py "a dog barking in the park" --semantic

# Synthesis controls for a generated clip (offline synth only)
python scripts/resolve.py "explosion" --sr 44100 --loudness 1.2

# Real-world audio: route to a configured API/connector, fail loudly if none
python scripts/resolve.py "rain on a metal roof" --realistic --duration 8 --output rain.wav

# Record which entry satisfied this intent (rewrites future ranking)
python scripts/resolve.py "ui click" --accept ui_click_confirm
python scripts/resolve.py "ui click" --no-feedback

# One-shot offline regression (synthetic -> hit -> bank -> generate -> gate -> API)
python scripts/resolve.py --smoke

# Connector / local CLI bridges (set MGLC_CMD / CONNECTOR_CMD)
python scripts/resolve.py "explosion" --provider mglc --commercial
python scripts/resolve.py "explosion" --provider connector --commercial
```

Output is a JSON result on stdout: `{source, path, score, license, provider}`.

## Scripts

- `scripts/library.py` — `load_library()`, `match_library()` (lexical + optional semantic cosine + license gate). Pure Python, no heavy deps.
- `scripts/semantic_engine.py` — text embedding with auto backend (onnx → st → zero-dep hash). `embed()/info()`. No HuggingFace needed.
- `scripts/fetch_semantic_model.py` — optional ONNX model download from ModelScope (domestic mirror) for full sentence-level recall.
- `scripts/procedural_bank.py` — 260 code-as-assets sound designs, 15 recipes; `list/search/render/render-one`, deterministic stdlib synthesis, shared scorer.
- `scripts/inspect_audio.py` — measured listening: `describe/compare/rank/pick/check` with LUFS, true peak, FFT bands, envelope, 0–10 quality score, A/B similarity and delivery gate. ffmpeg + stdlib only.
- `scripts/alter_audio.py` — natural-language DSP offsets (`更亮/更长/更柔和`, `--darker`, `--reverb`…); deterministic ffmpeg filters with before/after quality audit.
- `scripts/variation.py` — deterministic variation packs (pitch/tempo/EQ/gain) from one clip, with per-take LUFS/quality manifest.
- `scripts/loopify.py` — seam search + adaptive equal-power/equal-gain crossfade for seamless ambience loops, with measured seam quality.
- `scripts/dedupe.py` — gain-invariant landmark-hash fingerprints: `hash/compare/scan`, duplicate and near-duplicate (trim) detection.
- `scripts/auto_tag.py` — infer scene tags/keywords from measured audio; dry-run or fingerprint-checked registration into `index.json`.
- `scripts/feedback.py` — accept/reject relevance feedback stored in `library/feedback.json`; bounded re-ranking for repeated intents.
- `scripts/export_profiles.py` — engine-ready export trees for unity/unreal/fmod/wwise/web/mobile with naming conventions and `export_manifest.csv`.
- `scripts/benchmark.py` — reproducible retrieval benchmark: EN/CN golden set + nonsense rejection set, top-1/top-3/MRR/nDCG@3.
- `scripts/pack_qa.py` — pack-level loudness/peak/DC/sample-rate gate with non-destructive `--fix` into a separate directory.
- `scripts/layer_stack.py` — simultaneous layer compositing with per-layer gain/pan/EQ/offset and a shared compressor/limiter/loudness bus.
- `scripts/sfx_family.py` — expand one recipe along parameter axes into a rendered family; flags axes the recipe does not actually read.
- `scripts/transmit.py` — phone/radio/tinny/lo-fi/megaphone character with automatic source-loudness matching.
- `scripts/cluster_sounds.py` — acoustic clustering by block-normalized spectrum + dynamics; names misfiled singletons.
- `scripts/spectrogram.py` — publication-ready spectrogram/waveform PNGs with palettes and titles.
- `scripts/spatialize.py` — binaural placement (ITD/ILD/pinna/distance/air/early reflections) with place/sweep/report modes.
- `scripts/reverb_room.py` — shoebox RIR generation (image sources + diffuse tail) and deterministic convolution reverb.
- `scripts/onset_detect.py` — spectral-flux transient detection → timecodes, SRT/CSV, or ready-to-render compose cues.
- `scripts/bwf_meta.py` — broadcast WAV `bext` metadata + `sfxp` provenance chunk, non-destructive write and strict folder audit.
- `scripts/doctor.py` — installation self-check with exact repair commands; exit 0 means core checks pass.
- `scripts/granular.py` — deterministic granular stretch / pitch shift / texture cloud from one clip.
- `scripts/audio_search.py` — similarity search by acoustic fingerprint across library/folder/bank, with match explanations.
- `scripts/soundscape.py` — scene description → layered stems + mixed bus via `layer_stack.py`.
- `scripts/platform_targets.py` — named LUFS/TP targets (EBU/YouTube/Spotify/podcast/game/web) with normalize and strict audit.
- `scripts/video_align.py` — visual cut/impact detection → foley timecodes, compose cues or SRT.
- `scripts/audio_repair.py` — DC removal, short-clip declipping and steady-noise spectral subtraction (prototype).
- `scripts/ducking.py` — model-free VAD drives a fast-attack/slow-release ducking envelope on a bed.
- `scripts/ambisonic.py` — SN3D/ACN FOA encoding or 5.1/7.1 vector-panned beds with LFE feed.
- `scripts/bandwidth_extend.py` — harmonic or spectral high-frequency extension (texture, not restoration).
- `scripts/blind_test.py` — offline randomized A/B page with local vote export and a separate identity key.
- `scripts/i18n_intents.py` — JA/KO/ES/FR/DE request terms → canonical library intents, no API.
- `scripts/parallel_batch.py` — parallel resolution with deterministic ordering and a manifest, no index race.
- `scripts/voice_to_sfx.py` — spoken-style requirement → provider prompt; `--realistic` fails loudly without a connector.
- `scripts/game_events.py` — validate a game-audio state graph and emit FMOD/Wwise event tables, states and CSV.
- `scripts/sfx.py` — one CLI front door: discover every tool, route plain-language requests, pass through to any tool.
- `scripts/project_workspace.py` — versioned `.sfxproj` workspace with transactional writes, snapshots, diff and undo.
- `scripts/package_sign.py` — sha256 manifest + verify with separate missing/extra/changed verdicts.
- `scripts/diagnose.py` — rule-based audible-fault diagnosis with evidence and concrete fix commands.
- `scripts/reaper_export.py` — structurally validated Reaper `.RPP` export with tracks, items and markers.
- `scripts/timeline_editor.py` — offline single-file waveform editor exporting cues.json.
- `scripts/reference_match.py` — coarse 3-band spectral + loudness match to a reference.
- `scripts/import_library.py` — read-only external-folder scan, dedupe by hash, dry-run import.
- `scripts/provider_bridge.py` — provider list/check/route; realistic requests fail loudly with no connector.
- `scripts/benchmark_corpus.py` — licence-checked corpus with explicit hash-verified downloads and human-score CSV.
- `scripts/foley_materials.py` — deterministic foley from surface/action/force/shoe/seed with parameter sweeps.
- `scripts/motion_path.py` — Doppler + binaural render along flyby/orbit/linear/custom keyframe paths.
- `scripts/occlusion.py` — time-varying door/wall/head/curtain obstruction with smooth transitions.
- `scripts/reverb_zone.py` — constant-power crossfade between two room impulse responses.
- `scripts/beat_grid.py` — tempo detection, beat-grid snapping and an accent click track.
- `scripts/midi_export.py` — Type-1 MIDI export from cues with tempo map and velocity.
- `scripts/chain.py` — validate and run deterministic declarative DSP recipes.
- `scripts/project_build.py` — hash-cached workspace build that writes, signs and verifies a pack.
- `scripts/auto_organize.py` — dry-run acoustic classification, hash dedupe and optional copy/move.
- `scripts/cue_sheet.py` — production cue sheet CSV/XML with HH:MM:SS.mmm timecodes.
- `scripts/release_gate.py` — integrity + licence + loudness + QA gate with explicit blockers.
- `scripts/ab_metrics.py` — objective A/B deltas, similarity and concrete fix commands.
- `scripts/library_browser.py` — offline searchable audition HTML over library, bank and folders.
- `scripts/library_lint.py` — read-only index audit for missing, orphan, duplicate, unlicensed and non-portable entries.
- `scripts/search_index.py` — persistent acoustic fingerprints with incremental rebuild and identical ranking to audio_search.
- `scripts/script_to_foley.py` — script text to compose-ready cues plus a timed storyboard and unmatched-line report.
- `scripts/filename_normalize.py` — cross-platform naming with collision handling, dry-run default and a reversible map.
- `scripts/pack_delta.py` — sha256 pack diff with an incremental emit and CSV action manifest.
- `scripts/qa_report.py` — parse a regression log or run it, then produce a self-contained HTML report.
- `scripts/audio_watermark.py` — deterministic reference-based fragile watermark with a sidecar key and tamper check.
- `scripts/eq_designer.py` — RBJ biquad design, response plot and offline render from a declarative spec.
- `scripts/phase_align.py` — GCC-PHAT lag estimation and delay-corrected copies.
- `scripts/dynamic_range.py` — compressor, gate, expander and limiter with a gain-reduction log.
- `scripts/ir_import.py` — external IR analysis, RT60 estimate, 24-bit normalisation and convolution.
- `scripts/audio_stats.py` — batch metric distributions, z-score outliers and analysis flags.
- `scripts/hrtf.py` — measured HRTF/HRIR dataset loader with angular interpolation and FFT convolution; analytic fallback when no dataset installed.
- `scripts/robust_watermark.py` — 24-bit spread-spectrum watermark tolerant of MP3/OGG re-encoding; complements the fragile watermark.
- `scripts/ambience_long.py` — minute-scale seamless procedural ambience beds with density curves, event layers and loop-seam crossfade.
- `scripts/daw_export.py` — FCP7 XML export (Premiere/Resolve/FCP) and OMF-style CSV from compose-style cues.
- `scripts/contract_test.py` — executable acceptance contracts over measurable audio features; CI-friendly PASS/FAIL with evidence.
- `scripts/audibility.py` — Bark-band masking model estimating whether a sound is audible under dialogue/music/ambience.
- `scripts/sfx_bom.py` — audio supply-chain BOM: lineage, license impact analysis, hash drift verification.
- `scripts/capsule.py` — reproducibility capsule freezing design/assets/scripts/tool versions; replay and sha verify.
- `scripts/semantic_diff.py` — human-readable sound pack diff ("brighter / longer / louder / moved") with noise thresholds.
- `scripts/coverage_planner.py` — product event/UI list → coverage plan, gaps and SEDS drafts for missing sounds.
- `scripts/fault_injection.py` — chaos test: transcode/bit-crush/gain/trim degradations re-run an acceptance contract and report the failure boundary.
- `scripts/accessibility.py` — simulated hearing profiles, information retention, confusable pairs and attenuated audio rendering.
- `scripts/collision_analysis.py` — co-trigger game events: clipping, Bark masking, voice and priority budget risks.
- `scripts/sonic_map.py` — 2D PCA map of a library with crowded cells and empty regions turned into plain-language target descriptors.
- `scripts/size_optimizer.py` — search codec/bitrate/sample rate for the smallest encoding under loudness and spectral-drift constraints.
- `scripts/discriminability.py` — pairwise Bark+envelope+duration distance to find separate cues that still sound the same.
- `scripts/spectrum_allocator.py` — priority-based frequency slot plan for co-triggered cues with shift suggestions.
- `scripts/spatial_verify.py` — GCC-PHAT ITD measurement to verify where a binaural render actually places a sound.
- `scripts/memory_budget.py` — runtime PCM memory estimate, bus breakdown and concrete savings advice.
- `scripts/device_response.py` — simulate phone/laptop/TV/headphone responses and report surviving bands.
- `scripts/describe_sfx.py` — reverse-engineer a clip into descriptors and a SEDS draft.
- `scripts/gain_staging.py` — priority-driven relative LUFS plan with inversion detection.
- `scripts/scorecard.py` — composite pack health score with SVG radar across five dimensions.
- `scripts/artifact_detector.py` — clipping / DC / truncated HF / spectral holes / quantisation / phase cancellation scan.
- `scripts/changelog.py` — Markdown release notes from a semantic pack diff.
- `scripts/variation_audit.py` — check generated variations are different enough but still the same asset.
- `scripts/voice_scheduler.py` — simulate runtime voice allocation: priority/age/steal policies, per-group caps and every drop/steal decision.
- `scripts/transient_fidelity.py` — detect whether a lossy encode dulled a cue's attack (rise time, early energy, peak shift).
- `scripts/headroom_planner.py` — plan bus trim from co-trigger probability so simultaneous cues do not clip.
- `scripts/caption_timing.py` — sound-event cues → timed SRT/VTT/JSON captions with direction labels and importance filtering.
- `scripts/pan_law.py` — report/render constant-power vs linear pan laws; prevents 3 dB centre jumps across engines.
- `scripts/loudness_drift.py` — detect loudness creep between two pack revisions (per-cue + aggregate LUFS drift).
- `scripts/room_from_reference.py` — estimate T20/T30 and brightness from a reference recording, then render a cue in a matched room.
- `scripts/sample_accuracy.py` — predict how much of a cue's identity survives 22.05/16/8 kHz and low bit depth.
- `scripts/phase_coherence.py` — L/R correlation, mono fold-down loss, polarity flips and M/S balance; renders the fold for A/B.
- `scripts/bark_mask_budget.py` — spend Bark critical-band attention budget and name the cues that will be masked.
- `scripts/trigger_rate_limit.py` — find cues fired faster than they can be heard and propose per-cue cooldown limits.
- `scripts/exposure_dose.py` — NIOSH-style listening-exposure dose for repeated cues over a shift, with risk band and max repeats.
- `scripts/quality_badge.py` — self-contained SVG README badge from score / LUFS drift / masking / licence status.
- `scripts/retrieval_confidence.py` — retrieval trust: confidence, top1/top2 margin, decision path, semantic cache.
- `scripts/index_maintenance.py` — orphan/stale/missing acoustic-index entries with a prune/patch plan.
- `scripts/ambiguity.py` — score natural-language intent clarity; ask only the highest-value clarifying questions.
- `scripts/synthesizability.py` — grade a SEDS design BLOCKED/APPROXIMATION/ACCEPTABLE before rendering.
- `scripts/variation_constraints.py` — Bark-band perceptual distance bounds so variants are neither identical nor alien.
- `scripts/layer_alignment.py` — GCC-PHAT layer delay/polarity advice with per-layer gain compensation.
- `scripts/spatial_ci.py` — confidence intervals over repeated azimuth checks plus multi-distance cue stability.
- `scripts/reverb_calibration.py` — Schroeder T20/T30 measurement and closed-loop RT60 input suggestion.
- `scripts/gate_profiles.py` — versioned internal/platform/broadcast release gates from one table.
- `scripts/watermark_fec.py` — repetition-code payload FEC for the 24-bit watermark + real ffmpeg attack sweep.
- `scripts/ab_confidence.py` — bootstrap CI and sign test to mark A/B differences significant or inconclusive.
- `scripts/benchmark_strata.py` — stratified MRR by intent category to expose the weak slice.
- `scripts/score_explain.py` — configurable score weights with per-axis deduction accounting.
- `scripts/artifact_calibration.py` — honest artifact-detector true/false-positive rates on synthetic controls.
- `scripts/measured_data.py` — validated HRIR/device/audiogram import; unimported kinds stay ADVISORY, no fabricated measurements.
- `scripts/mcp_server.py` — MCP stdio + loopback HTTP JSON-RPC server exposing one hundred and thirty-eight tools to other agents; no SDK needed.
- `scripts/batch_resolve.py` — batch intents into a sound pack (`manifest.csv` + `batch_report.json`); txt/json/jsonl/inline/preset inputs, optional provenance tagging.
- `scripts/compose.py` — timeline composer: file/bank/library/query cues with offsets, gain, fade and repeat → one deterministic WAV. Spec in `references/composition-spec.md`.
- `scripts/license_audit.py` — commercial-readiness gate: license classification, placeholder/source checks, file existence and embedded-vs-manifest metadata agreement.
- `scripts/generate.py` — `get_provider()` factory + realistic routing: `LocalAudioGenProvider`, `ElevenLabsProvider`, `StabilityProvider`, `HttpAudioProvider` (generic connector), `SoniloProvider`, `MGLCProvider` (芒果灵创 CLI), `ConnectorProvider` (AE互联/通用桥接), `OfflineSyntheticProvider` (zero-dep stdlib fallback). Env/config details in `references/connectors.md`.
- `scripts/resolve.py` — CLI entrypoint implementing the workflow above.
- `scripts/get_sfx.py` — conversational front-end: resolves by requirement and writes the WAV into `--out-dir` (default `./sfx`), with a JSON summary. The curated library is not grown unless `--write-back`.
- `scripts/validate_seds.py` — **preflight gate** for a SEDS design: schema check (jsonschema if available, built-in fallback) + semantic checks (duplicate ids, unparseable pitch, envelope/onset vs duration, engine dispatchability). `--json` for CI, `--strict` to fail on warnings.
- `scripts/synth_seds.py` — **design-document front door**: read a SEDS JSON, per-entry dispatch to the right exact synthesizer, emit `master/ delivery/ android_raw/`. Supports `--incremental` fingerprint caching and `--verify` ffmpeg re-measurement. Use for precise specs (note names, ms, LUFS), not vague intent.
- `scripts/synth_multitimer.py` — parameter-exact synth for `timbre`-driven entries (wood/glass inharmonic partials, T60, mallet noise, room reverb, note sequences). BS.1770-4 LUFS with gating. `--seds X.json --out DIR`.
- `scripts/synth_expansion.py` — parameter-exact synth for `kind`-driven entries (glide/airflow/bell/struck) with strict true-peak, DC-block, and 5ms tail-silence guarantees. `--seds X.json --out DIR`.
- `scripts/synth_specs.py` — reproduces the fixed 24-sound `SOUND_SPECS` set (mono 48k). `--out DIR`.
- `scripts/audio_post.py` — EBU R128 two-pass `normalize`, multi-format `convert` (wav/ogg/mp3/flac) and provenance `tag` (single file or batch dir) via ffmpeg.
- `scripts/convert_format.py` — full-format conversion front door: 32 registered extensions (WAV 16/24/32/float, FLAC, ALAC, WavPack, TTA, AIFF, AU, CAF, MP3, OGG/OGA, Opus, AAC/M4A/M4B/MP4, WMA/ASF, MP2, AC3, DTS, AMR-NB, Speex, WebM, MKA, 3GP, MPEG-TS). `list` probes this ffmpeg build and honestly reports which codecs/muxers are missing; `probe` inspects a source; `convert` handles single files or whole directories with --bitrate/--quality/--sample-rate/--channels, --dry-run and a CSV manifest. Hard codec constraints (e.g. AMR-NB 8 kHz mono) are applied automatically.
- `scripts/build_index.py` — embed the library with sentence-transformers for `--semantic` mode. Incremental by default; `--rebuild-embeddings` clears all stale vectors (use after a model switch).
- `scripts/download_samples.py` — fill `library/sounds/` with audio: scene-appropriate procedural placeholders (offline default; timbre auto-selected per entry — click / noise-burst / bell / ambient / animal-sweep / buzzer), `--manifest` real CC0 URLs, `--ingest <dir>` a local SFX pack, `--force` re-synth, or `--check` verification.
- `scripts/smoke_test.py` — one-shot offline regression: synthetic acquire → library hit → generate+write-back → commercial gate → rebuild-embeddings degradation → offline provider → get_sfx delivery. Prints PASS/FAIL, exits non-zero on failure.
- `scripts/project_check.py` — repository consistency audit: runtime, script syntax, unused and missing imports, MCP registry, CLI routes, SKILL.md tool list, regression baseline, section numbering, `.skill` package contents and user-level copy hashes. Run after every tool/doc change or add `--json` for CI.
- `scripts/launch_ui.py` — launcher for the standalone WPF console in `app/`; `launch(tab, select)` is the agent entry point (MCP `open_console` / `sfx.py launch_ui`): it focuses an already-running console and switches its view instead of opening a second window; `--build`/`--status`/`--close` for build and control.
- `app/` — WPF desktop console (native window, software rendered): feature overview, sound library, generated packs (each file name carries a 转换格式 button that opens a format-only dialog backed by `convert_format.py`, writing to the user's home directory) and system info, with waveform preview and WAV playback. Reads `references/feature-catalog.json`.

## Library schema

The bundled `library/index.json` already pre-populates a set of open-source sound entries (UI / game / ambient / animal) with a `source` field naming the upstream CC0/free pack each clip should come from. The `.wav` files are **not** bundled (binary assets) — drop the named files into `library/sounds/` to make them playable; until then the resolver still matches them by intent and returns the path. See `references/setup.md` §1 for the source list.

Each sound entry:

```jsonc
{
  "id": "ui_click_confirm",
  "file": "sounds/ui_click_confirm.wav",   // relative to library/index.json
  "sceneTags": ["ui", "click", "confirm"],  // exact-match tags (high weight)
  "keywords": ["click", "tap", "确定"],      // substring/overlap (medium weight)
  "prompt": "a soft UI click confirmation sound", // used if synthesized
  "license": "royalty_free",                // royalty_free|commercial_safe|non_commercial
  "duration": 0.3,
  "priority": 1
}
```

For matching/licensing details and the copyright matrix, see `references/setup.md`.

## 继续优化

逐功能的下一步优化方向见 `references/optimization-roadmap.md`：覆盖全部 138 个工具，按 P0/P1/P2 标注优先级，并给出建议执行顺序。每次改动后运行 `python scripts/project_check.py` 与 `python scripts/smoke_test.py`。

## Cleanup / 彻底清除

要无残留地移除本 skill 及其所有依赖，见 `references/cleanup.md`（含删除目录命令、Python 包卸载清单、以及将来在可访问 HuggingFace 的环境中用 venv 恢复增强能力的步骤）。核心能力（关键词检索 + 离线合成）零外部重依赖，删除目录即彻底清除。
