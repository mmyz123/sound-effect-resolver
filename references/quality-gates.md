# Measurable quality gates: benchmark, pack QA, layer stacks

The difference between "sounds fine to me" and a shippable asset pipeline is
that the second one measures. These three tools add the missing measurements.

## 1. Retrieval benchmark (`benchmark.py`)

```bash
python scripts/benchmark.py
python scripts/benchmark.py --md bench.md
python scripts/benchmark.py --json
```

A fixed golden set (23 English/Chinese/paraphrase intents), a 12-case bank set
and a 3-case nonsense rejection set are replayed against three retrieval paths:
lexical, semantic (hash embedding), and the 260-entry procedural bank.

Reported metrics: **top-1 accuracy, top-3 hit rate, MRR, nDCG@3** and
**false-accept rate**. Failures are listed with the exact query, expected id and
what was returned, so a scorer change cannot quietly regress Chinese intents or
start accepting gibberish. No randomness, no network, no model download.

This is the regression net for edits to `library.py` scoring, `semantic_engine.py`
synonyms and the procedural bank. Run it before and after any matching change.

## 2. Pack-level QA and repair (`pack_qa.py`)

```bash
python scripts/pack_qa.py --dir ./ui_pack --strict
python scripts/pack_qa.py --dir ./ui_pack --csv qa.csv
python scripts/pack_qa.py --dir ./ui_pack --fix --fix-dir ./ui_pack_fixed \
                          --target-lufs -18
```

Twenty individually valid clips can still ship badly when one is 8 dB louder,
one has a DC offset and three use a different sample rate. `audit()` measures
every file and computes pack-level outliers relative to the **median LUFS**
(or `--target-lufs`):

- `LOUDNESS_OUTLIER` when a clip differs from the reference by more than `--tol`
  dB (default 3).
- `TRUE_PEAK_HIGH`, `CLIPPING`, `DC_OFFSET`, `NEAR_SILENCE`.
- `SAMPLE_RATE_MISMATCH` against the pack's dominant rate.

`--strict` exits 1 on any blocking issue, so it can gate a build. `--fix`
writes normalized/resampled copies into a separate folder — **sources are never
modified** — and re-audits the untouched remainder.

## 3. Short-clip loudness correction (`audio_post.py`)

Clips shorter than loudnorm's 400 ms analysis gate report `input_i = -inf`.
Feeding the `-70` fallback into pass 2 used to apply a huge gain that the true
peak ceiling immediately clipped, landing several dB away from target. The
normalizer now measures K-weighted short LUFS for those clips, applies a
gain capped by the source true peak, and runs one bounded correction pass.
A 180 ms click now normalizes to within ~0.1 dB of the target.

The K-weighting biquads are defined for 48 kHz; `measure_short_lufs()` resamples
to 48 kHz before filtering so a 22.05 kHz source is not biased by several dB.

`inspect_audio.decode()` also uses amplitude-preserving stereo→mono averaging
(0.5/0.5) instead of ffmpeg's power-preserving 0.707 matrix. Correlated pan
layers no longer sum above 1.0 in analysis and produce a false `CLIPPING` flag.

## 4. Composite layer stacks (`layer_stack.py`)

```bash
python scripts/layer_stack.py design.json --out boss_hit.wav
```

`compose.py` handles *when* sounds happen; `layer_stack.py` handles *what they
are made of*. Several sources are rendered at the same moment with independent
gain, pan, highpass/lowpass and start offset, then summed through one
compressor / limiter / loudness bus.

Sources can be a file path, `bank:<id>`, or `query:<text>` (resolved through
the normal library → bank → generate chain). Pan uses equal-power coefficients.
The final limiter runs after loudnorm because output resampling can overshoot
the true-peak ceiling by ~0.1 dB.

```json
{
  "name": "boss_hit",
  "layers": [
    {"source": "bank:battle_explode_grenade", "gain_db": -2,
     "pan": 0, "highpass_hz": 60, "lowpass_hz": 3000},
    {"source": "./crack.wav", "gain_db": -6, "pan": 0.3, "at_ms": 12},
    {"source": "query:metallic ring", "gain_db": -12, "pan": -0.4}
  ],
  "bus": {"compress": true, "lufs": -16, "tp": -1.5, "sr": 48000}
}
```

Rendering is deterministic (verified in the smoke test) and the report includes
each layer's resolved filter chain plus measured LUFS, true peak and quality.
