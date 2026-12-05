# Library hygiene, planning inputs and delivery validation

These tools close the gaps between "a sound exists" and "a pack can be
trusted": index integrity, fast audio-query search, script-to-foley planning,
portable naming, incremental delivery, provenance and batch measurement.
All are offline and deterministic; none deletes or modifies a source unless
an explicit `apply` flag is supplied.

## Library consistency

```bash
python scripts/library_lint.py library/index.json
python scripts/library_lint.py library/index.json --no-orphans --json-out lint.json
```

Reports `PASS` / `WARN` / `FAIL` with one row per problem: missing indexed
files, orphan audio files, duplicate content by sha256, unknown licence,
missing duration, and non-portable paths (non-ASCII, whitespace, absolute,
over 120 characters). Every issue carries a concrete `fix` string. The tool
is strictly read-only.

## Persistent audio-query index

`audio_search.py` recomputes a fingerprint for every candidate on each query.
`search_index.py` stores those fingerprints once and reuses them while the
file hash is unchanged:

```bash
python scripts/search_index.py build --library library/index.json --bank
python scripts/search_index.py status
python scripts/search_index.py query ref.wav --limit 5
python scripts/search_index.py build --library library/index.json --force
```

The index is a compact JSON file at `library/.search-index.json` by default.
`build` reports `reused` / `computed` / `failed` so incremental refreshes are
auditable. `status` rehashes indexed files and lists stale labels. `query`
uses the same distance and explanation logic as `audio_search.py`, so ranking
is identical — only the repeated feature extraction is skipped.

## Script to foley design

```bash
python scripts/script_to_foley.py "雨夜。他快步走。金属撞击声后是玻璃碎裂。" --validate
python scripts/script_to_foley.py @scene.txt --out design.json --storyboard board.json
```

Rules match Chinese and English action/onomatopoeia words and map them to
procedural-bank prompts. `--pace-cjk` and `--pace-en` control estimated
timing; `--gap-ms`, `--offset-ms`, `--length-ms`, `--gain-db` and `--per-line`
control cue placement. The emitted `design.json` uses the `sfx.compose.v1`
schema and can be fed directly to `compose.py`. `--validate` asks the bank
matcher which design each cue resolves to. Unmatched lines are reported
explicitly rather than silently dropped. The timing is an estimate from text
length, not a substitute for a locked picture.

## Portable filenames

```bash
python scripts/filename_normalize.py sounds/
python scripts/filename_normalize.py sounds/ --mode ascii --apply --map-out rename.json
python scripts/filename_normalize.py sounds/ --apply --copy --destination dist/
```

Modes: `slug` (ASCII lower-case with underscores, keeps CJK only when no
ASCII remains), `ascii` (forced ASCII with a stable hash for untranslatable
names), `lower`, `upper`, `keep`. Collisions get numeric suffixes. Dry-run is
the default; `--apply` renames, `--copy` copies. The mapping table records
old → new so the operation is reversible. Existing targets are never
overwritten.

## Incremental delivery

```bash
python scripts/pack_delta.py v1/ v2/ --emit delta/ --manifest delta.csv
```

Diffs by sha256 and separates `added`, `removed`, `changed` and `unchanged`
while ignoring build metadata files. `--emit` copies only added and changed
files into a partial pack; removals are listed in the CSV manifest rather
than silently applied downstream.

## QA report

```bash
python scripts/qa_report.py /path/to/smoke.log --out qa.html
python scripts/qa_report.py --run --out qa.html --json-out qa.json
```

Parses `[PASS]` / `[FAIL]` / `[SKIP]` lines, groups them by the leading
check prefix, and writes a self-contained HTML report with pass rate and
expanded failure details. `--run` executes the offline regression first.

## Reference-based fragile watermark

```bash
python scripts/audio_watermark.py embed src.wav out.wav --seed 42
python scripts/audio_watermark.py detect out.wav
python scripts/audio_watermark.py detect other.wav --key out.wav.wmkey
```

Embeds a deterministic pseudo-random gain pattern over 48 sub-bands between
1.2 and 7 kHz and stores the pre-embedding sub-band energies in a `.wmkey`
sidecar. Detection normalises away global gain, then correlates the relative
energy changes with the key's sequence. Correct key scores 1.0; unrelated
audio and wrong keys stay below the default 0.5 threshold. The sidecar also
holds the watermarked file's sha256, so tampering is reported separately.

This is a **fragile, reference-based** watermark: it proves provenance when
the sidecar is available and detects alteration, but it does not survive
re-encoding, trimming or heavy processing, and it is not a blind watermark.
Use `package_sign.py` when a plain integrity manifest is sufficient.

## EQ design and rendering

```bash
python scripts/eq_designer.py design eq.json --svg response.svg --csv response.csv
python scripts/eq_designer.py apply src.wav out.wav eq.json
```

`eq.json` uses `sfx.eq.v1` with a `bands` array; each band has `type` from
`lowpass`, `highpass`, `peaking`, `lowshelf`, `highshelf`, `notch`, plus `f0`,
optional `gain_db` and `q`. Design emits RBJ biquad coefficients, a summed
response plot and a spec hash; apply cascades the same coefficients offline.
The implementation is deterministic and free of heavy DSP dependencies.

## Delay estimation and alignment

```bash
python scripts/phase_align.py reference.wav late.wav --out-dir aligned/
python scripts/phase_align.py ref.wav a.wav b.wav --max-lag-ms 500
```

GCC-PHAT estimates the lag of each target relative to the reference and
writes delay-corrected copies when `--out-dir` is given. Positive delay means
the target arrives later. Confidence near zero means the estimate is not
trustworthy; use broadband material, not a pure tone, when measuring.

## Dynamics

```bash
python scripts/dynamic_range.py src.wav out.wav --mode compressor \
  --threshold-db -24 --ratio 4 --knee-db 6 --attack-ms 5 --release-ms 120
python scripts/dynamic_range.py src.wav out.wav --mode gate --threshold-db -40
python scripts/dynamic_range.py src.wav out.wav --mode limiter --log-csv gr.csv
```

Four modes share one envelope follower: compressor, gate, expander and
limiter. The limiter forces a -1.5 dB threshold at 20:1 with fast attack.
Every run reports maximum and mean gain reduction, active ratio and input /
output RMS, with an optional downsampled gain-reduction log.

## External impulse responses

```bash
python scripts/ir_import.py normalise raw_ir.wav clean_ir.wav
python scripts/ir_import.py convolve src.wav clean_ir.wav wet.wav --wet 0.3
```

`normalise` measures leading silence, peak, DC offset and an estimated RT60
from Schroeder integration, then trims, removes DC and writes a peak-matched
24-bit mono IR. `convolve` applies an external IR with independent dry/wet
gains and preserves the full decay tail. `reverse_suspect` flags IRs whose
energy is concentrated at the end; it is a warning, never an automatic flip.

## Batch acoustic statistics

```bash
python scripts/audio_stats.py sounds/ --csv stats.csv --json-out stats.json
```

Analyses every audio file in one or more directories, summarises duration,
peak, RMS, crest factor, spectral centroid, flatness, LUFS and true peak,
and lists outliers beyond `--z` standard deviations plus files carrying
analysis flags. It is a triage aid: an outlier is a reason to listen, not a
verdict.
