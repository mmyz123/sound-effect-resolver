# Delivery workflows: variations, loops, dedupe, auto-tagging, feedback, engine export

These six tools turn "I have a sound" into "I can ship a sound set", without
adding model dependencies. All are deterministic and ffmpeg + stdlib only.

## 1. Deterministic variations (`variation.py`)

Game UI triggers the same sound hundreds of times; identical repeats sound
like a bug. One source clip becomes N measured takes with a fixed seed.

```bash
python scripts/variation.py click.wav --out ./click_vars --count 8 --seed 7
python scripts/variation.py hit.wav --preset wide --lufs -18 --include-original
```

- Pitch shift is `asetrate` + `aresample` + inverse `atempo`, so **duration is
  preserved** while pitch moves; a separate `atempo` applies intentional tempo.
- Presets: `subtle` (±1 semitone), `game` (±2), `wide` (±4).
- Every take is EBU R128 normalized (unless `--no-normalize`) and re-measured
  with `inspect_audio`; `variations.csv` records semitones, tempo, gain, EQ,
  LUFS, peak and quality score.
- Same seed + same parameters → byte-identical WAVs. Verified in the smoke test.

Use `alter_audio.py` instead when you want one specific edit ("make this
brighter"); use `variation.py` when you want a whole family of takes.

## 2. Seamless loops (`loopify.py`)

```bash
python scripts/loopify.py rain.wav --out rain_loop.wav --crossfade 300
python scripts/loopify.py wind.wav --start-ms 500 --end-ms 4200 --json
```

- With no explicit range it searches the last 50% of the clip for the window
  whose head/tail best match, using a composite of **level match (45%)**,
  **five-band spectral match (35%)** and **absolute waveform correlation (20%)**.
  Raw correlation alone wrongly rejects stationary noise, whose independent
  windows never correlate even though crossfading them is inaudible.
- Crossfade mode is adaptive: equal-power for correlated/tonal material,
  equal-gain for uncorrelated noise (equal-power costs ~3 dB in the middle of
  an uncorrelated seam).
- Output reports `seam_score`, `seam_correlation`, `crossfade_mode`, and a
  20 ms windowed RMS delta at the seam. A score below 0.4 emits a warning —
  a bell with a long decay cannot be made into a clean loop by crossfading.

## 3. Perceptual dedupe (`dedupe.py`)

Simplified landmark hashing: local spectral peaks in each 1024-sample frame
are paired with peaks 1–16 frames later; `(f1, f2, dt)` triples form a set.
Peaks are picked relative to each frame's own maximum, so the hash is
**gain-invariant**.

```bash
python scripts/dedupe.py compare a.wav b.wav
python scripts/dedupe.py scan --dir ./new_pack --recursive
python scripts/dedupe.py scan --library
```

- `jaccard >= 0.80` or `containment >= 0.92` → `DUPLICATE`.
- `jaccard >= 0.28` or `containment >= 0.52` → `NEAR_DUPLICATE` (catches trims).
- Identical and gain-changed copies score 1.0; unrelated ambience vs a click
  scores ~0.07. `auto_tag --apply` runs this check before registering a clip.

## 4. Auto tagging (`auto_tag.py`)

Measures a clip and maps acoustic features to scene tags + bilingual keywords.

```bash
python scripts/auto_tag.py click.wav --id ui_soft_click --json
python scripts/auto_tag.py --scan-dir ./new_pack --apply --license commercial_safe
```

- Rules cover short transients (UI click), mid impacts, boom/low, bright tonal
  chimes, long noisy ambience, air/wind, sustained beds, dark/bright timbre.
- A short transient is explicitly excluded from ambience rules — a bright
  noise-like click would otherwise be tagged as wind.
- Dry-run by default. `--apply` requires an explicit `--license` (unknown is
  refused), fingerprints against existing entries to skip duplicates, and
  writes `sceneTags`, `keywords`, English `prompt`, `duration`, `source` and
  `auto_tag_confidence` into `index.json`. The generated prompt keeps
  semantic search working for auto-tagged clips.

## 5. Relevance feedback (`feedback.py`)

`library/index.json` scoring is deterministic but two entries can tie. Record
which one actually worked and future identical/token-identical queries are
re-ranked by a bounded nudge.

```bash
python scripts/feedback.py accept "ui click" ui_click_confirm
python scripts/feedback.py reject "ui click" ui_error_buzz
python scripts/feedback.py stats
python scripts/resolve.py "ui click" --accept ui_click_confirm
python scripts/resolve.py "ui click" --no-feedback   # ignore learned data
```

- Stored in `library/feedback.json` next to the library; delete that one file
  to reset, or `feedback.py reset --yes`.
- Query keys are token-sorted, so "ui click" == "click ui"; CJK preserved.
- Net score is clamped to ±3, each unit shifts the 0–1 match score by 0.18.
  Feedback is a ranking nudge, **not a new gate**: it cannot promote a clip
  that fails the license gate or clear a threshold it would otherwise miss.

## 6. Engine export profiles (`export_profiles.py`)

```bash
python scripts/export_profiles.py --dir ./ui_pack --out ./ship --profile unity,web
python scripts/export_profiles.py --manifest ./pack/manifest.csv --out ./ship --profile all
python scripts/export_profiles.py --library --out ./ship --profile fmod,wwise --lufs -18
```

| Profile | Folder | Format | Naming |
|---|---|---|---|
| unity | `Assets/Audio/SFX` | 44.1 kHz / 16-bit WAV | PascalCase |
| unreal | `Content/Audio/SFX` | 44.1 kHz / 16-bit WAV | `S_` + PascalCase |
| fmod | `SFX` | 48 kHz / 24-bit WAV | snake_case |
| wwise | `Audio/SFX` | 48 kHz / 24-bit WAV | PascalCase |
| web | `assets/sfx` | 48 kHz OGG | kebab-case |
| mobile | `res/raw` | 44.1 kHz MP3 | snake_case |

Inputs can be a folder, a `batch_resolve.py` manifest, or the library. CJK
names are preserved. `--lufs` applies two-pass R128 normalization before the
format conversion. `export_manifest.csv` records source, output, format,
license, duration, LUFS and peak for every exported file; license metadata is
embedded into the delivered audio when the source provides it.
