# Workflow extensions

The tools below close the loop from a requirement to a shipped, audited and
collaboratively reviewed pack. They reuse the library, bank, resolver and
renderer rather than adding a parallel stack; all are offline and deterministic
unless a provider connector is explicitly configured.

## 1. Retrieve by sound, not by words (`audio_search.py`)

Fingerprints a clip with 16 log-spaced bands plus brightness, flatness, crest,
zero crossings, attack and duration, then ranks candidates by weighted cosine.
Level changes do not affect the score; the explanation names the cue that made
a match (spectrum, brightness, noise/texture, transient, attack).

```bash
python scripts/audio_search.py query ref.wav --library --limit 5
python scripts/audio_search.py query ref.wav --dir ./new_pack --explain
python scripts/audio_search.py query ref.wav --bank --limit 5
```

`--bank` renders the whole procedural catalog into a temporary folder before
searching, so it is slower than a folder/library query. Use it to find a design
to use as a starting point, not for real-time lookup.

## 2. Scene → layered soundscape (`soundscape.py`)

Parses a scene description into recognizable elements (rain, wind, night,
traffic, fire, ocean, birds, footsteps, drips, clock, door, metal, thunder,
typing, crowd), then expands rhythmic elements into offsets and calls
`layer_stack.py` for the mix. Unknown words are ignored, not guessed.

```bash
python scripts/soundscape.py "雨夜 小巷 脚步" --out ./alley --duration 8
python scripts/soundscape.py "forest birds wind" --dry-run
```

Outputs `design.json`, `mix.wav`, `stems/layer_*.wav` and `report.json`.
`--lufs` / `--tp` set the bus; `--no-stems` keeps only the mix. Elements with
no bank design are resolved through the library-first path (`query:` sources).

## 3. Platform loudness targets (`platform_targets.py`)

Named target table instead of an arbitrary LUFS number: `ebu_r128` (-23),
`youtube` (-14), `spotify` (-14), `apple_music` (-16), `podcast` (-16),
`game` (-18), `mobile_ui` (-20), `web` (-16).

```bash
python scripts/platform_targets.py list
python scripts/platform_targets.py normalize clip.wav --out yt.wav --target youtube
python scripts/platform_targets.py audit ./delivery --target game --strict
```

`normalize` adds a capped second pass because loudnorm can overshoot on short
clips. `audit` checks LUFS and true peak per file and exits non-zero under
`--strict`. These are delivery references, not legal certification.

## 4. Visual-event alignment (`video_align.py`)

Samples grayscale frames with ffmpeg, scores pixel difference plus luma jump,
and picks adaptive peaks. Emits event times for syncing foley to picture.

```bash
python scripts/video_align.py clip.mp4 --out events.json --fps 4
python scripts/video_align.py clip.mp4 --cues cues.json --cue-query footstep
```

`--fps` is a speed/accuracy trade-off; `--min-gap-ms` suppresses duplicate
markers within one cut. The output cue file is directly consumable by
`compose.py`. Gradual fades score low; use it for cuts and impacts.

## 5. Conservative repair (`audio_repair.py`)

DC removal, interpolation of short clipped runs, then STFT spectral subtraction
using either an explicit noise window or the quietest detected frame.

```bash
python scripts/audio_repair.py bad.wav --out clean.wav \
    --dc --declip --denoise --noise-start 0 --noise-end 250
```

The report states how many samples were interpolated and the measured level
change. Spectral subtraction removes *steady* noise and invents no new content,
but it can thin a signal: audition before delivery. The tool labels itself as a
prototype for this reason.

## 6. Dialogue ducking (`ducking.py`)

A model-free VAD approximation (RMS + zero crossings + spectral flatness) drives
a fast-attack / slow-release gain envelope on a background bed.

```bash
python scripts/ducking.py voice.wav music.wav --out-dir ./ducked --depth 0.65
```

Writes `ducked_bed.wav` and `ducked_mix.wav`, and reports the active-frame ratio
and mean gain. Cheap and inspectable; a trained VAD will separate music from
speech more reliably in dense mixes.

## 7. Spatial formats (`ambisonic.py`)

FOA B-format in SN3D normalization / ACN order (W, X, Y, Z), or 5.1 / 7.1 beds
with vector panning and a low-passed LFE feed. Multiple sources can be supplied
as a JSON list.

```bash
python scripts/ambisonic.py s.wav --out foa.wav --format foa --azimuth 45 --elevation 20
python scripts/ambisonic.py --sources plan.json --out bed.wav --format 71
```

Reports per-channel RMS and the channel order. beds use simple pairwise
vector panning, not a full downmix matrix.

## 8. Bandwidth extension (`bandwidth_extend.py`)

`harmonic` adds odd harmonics through soft saturation at the same rate;
`spectral` upsamples to twice the rate and mirrors the spectrum into the new
top octave with deterministic phase.

```bash
python scripts/bandwidth_extend.py narrow.wav --out wide.wav --mode spectral
python scripts/bandwidth_extend.py narrow.wav --out warm.wav --mode harmonic --amount 0.3
```

This invents high-frequency texture; it cannot restore information that was
never recorded. Output is peak-normalized and marked with an audition warning.

## 9. Blind A/B review (`blind_test.py`)

Pairs two folders, randomizes which unseen label maps to which take (seeded),
and writes a self-contained HTML page with local vote export. The identity key
is written beside the page, deliberately not embedded in it.

```bash
python scripts/blind_test.py --a ./take_a --b ./take_b --out ab.html --seed 7
```

Keep `ab_key.json` private until votes are exported, or the test stops being
blind. No network or analytics is used.

## 10. Multilingual intents (`i18n_intents.py`)

Rewrites Japanese, Korean, Spanish, French and German surface forms into the
canonical English intents the matcher already understands, retaining the
original text as a fallback. No translation API.

```bash
python scripts/i18n_intents.py "クリック音が欲しい"
python scripts/i18n_intents.py --batch queries.txt --out mapped.json
```

Unknown languages pass through unchanged and are flagged `fallback: true`.

## 11. Parallel batches (`parallel_batch.py`)

Runs many resolutions in a worker pool, disables index write-back in workers to
avoid a race, and emits the manifest in original query order regardless of
completion order.

```bash
python scripts/parallel_batch.py queries.txt --out ./pack --workers 4
```

Each row records source, license, delivered file and any error. It never
mutates the shared library index; use `auto_tag.py` afterwards if the new clips
should become searchable.

## 12. Spoken-style requirements (`voice_to_sfx.py`)

Rewrites a natural-language requirement into a provider prompt, reusing the
multilingual intent mapper. `--realistic` requires a configured connector or
API and otherwise fails loudly with the exact environment variables to set.

```bash
python scripts/voice_to_sfx.py "低沉的金属撞击" --out hit.wav --duration 2
python scripts/voice_to_sfx.py "rain on a metal roof" --out rain.wav --realistic
python scripts/voice_to_sfx.py --batch lines.txt --out-dir ./generated
```

Without `--realistic`, an unavailable local diffusion backend transparently
falls back to the offline synthesizer, and the report says which provider
actually ran. With `--realistic`, no silent procedural stand-in is produced.

## Original-feature layer: six tools no other sound tool has

These six were designed for gaps unique to this project's deterministic,
spec-driven workflow. None is a wrapper around an external generator.

### 1. Executable acceptance contracts (`contract_test.py`)
SEDS says how to build a sound; a contract says what counts as acceptable.
Assertions cover duration, true peak, LUFS, attack, DC, spectral centroid and
loop seam, with `min/max/eq/in` operators. Re-running a contract months later
on a rebuilt pack yields the same verdict. Exit 0 = PASS, 1 = FAIL.

```bash
python scripts/contract_test.py example
python scripts/contract_test.py check --root delivery --out contract.json
python scripts/contract_test.py run contract.json --root delivery --strict
```

### 2. Audibility budget (`audibility.py`)
Simplified Bark-critical-band simultaneous masking: will the sound be heard
under dialogue / music / ambience? Returns an audibility score (0-100), a
verdict and a suggested gain change. Advisory only — not measured
psychoacoustics, but useful for comparing mix contexts before committing.

```bash
python scripts/audibility.py budget sfx.wav --mask-db -10 --mask-type music
python scripts/audibility.py analyse sfx.wav --mask music.wav --mask dialogue.wav
```

### 3. Audio supply-chain BOM (`sfx_bom.py`)
Builds a queryable lineage graph over a delivery: source, license, processing
chain, seed, tool versions and sha256 per clip. `impact --source X` shows
which delivered clips would be affected if a source were revoked. `verify`
re-hashes every asset and reports drift.

```bash
python scripts/sfx_bom.py build delivery --out bom.json
python scripts/sfx_bom.py impact bom.json --source CC0_pack_A
python scripts/sfx_bom.py verify bom.json
```

### 4. Reproducibility capsule (`capsule.py`)
Freezes design + assets + exact script bytes + tool versions + command into
a self-contained `.sfxc` zip. `replay` unpacks into a clean workspace and
re-runs the recorded command; `verify` compares sha256. This only works
because the whole pipeline is deterministic — it is the project's structural
advantage over generative-model tools.

```bash
python scripts/capsule.py freeze --design seds.json --out pack.sfxc \
    --asset source.wav --command "python scripts/synth_seds.py --seds design/seds.json --out out"
python scripts/capsule.py replay pack.sfxc --work ./rebuild
```

### 5. Semantic audio diff (`semantic_diff.py`)
sha256 says "changed"; this says *what* changed in human terms — brighter,
longer, quieter, more dynamic — using materiality thresholds so re-encoding
noise does not flood the report. Pack mode also reports added/removed clips.

```bash
python scripts/semantic_diff.py files old.wav new.wav
python scripts/semantic_diff.py pack old_pack/ new_pack/ --csv changes.csv
```

### 6. Coverage planner (`coverage_planner.py`)
From a product's event/UI requirement list to a coverage plan: what exists in
the library or bank, what is missing, and SEDS drafts for the gaps. Closes the
loop from "we need sounds" to "here are the exact specs to synthesize".

```bash
python scripts/coverage_planner.py example
python scripts/coverage_planner.py plan requirements.json \
    --library library/index.json --bank library/procedural_bank.json \
    --out plan.json --seds-out gaps_seds.json
python scripts/coverage_planner.py table plan.json --out coverage.csv
```

## Robustness, accessibility and planning layer (six more tools)

### 7. Fault injection (`fault_injection.py`)
Runs an acceptance contract against deliberately degraded copies of a
sound: MP3/OGG/AAC transcodes, low-pass, gain drops, trims, 8 kHz
resampling, bit-crush, noise and DC offset. `sweep` reports which mutations
survive and exactly which constraint broke in the others — the failure
boundary of a design under realistic delivery conditions.

```bash
python scripts/fault_injection.py mutations
python scripts/fault_injection.py sweep sfx.wav --contract contract.json --out ./faults
```

### 8. Accessibility audit (`accessibility.py`)
Simplified audiograms (mild/moderate presbycusis, 3-6 kHz noise notch,
low-frequency loss, single-ear deficit) applied in the frequency domain.
`audit` reports information retention and which Bark bands die; `matrix`
finds pairs that are distinct with normal hearing but confusable with loss;
`simulate` renders the attenuated audio for listening.

```bash
python scripts/accessibility.py audit a.wav b.wav --profile presbycusis_moderate
python scripts/accessibility.py matrix a.wav b.wav --profile noise_induced
python scripts/accessibility.py simulate a.wav heard.wav --profile presbycusis_mild
```

### 9. Co-trigger collision analysis (`collision_analysis.py`)
From a game event table, groups events sharing a trigger, sums their audio,
and reports clipping, Bark-band masking of each cue by the others, voice
budget and priority ties. Risk types: CLIP_RISK / MASKED_CUE /
VOICE_OVERFLOW / PRIORITY_TIE.

```bash
python scripts/collision_analysis.py example
python scripts/collision_analysis.py analyse events.json --root ./assets --out report.json
python scripts/collision_analysis.py table report.json --out risks.csv
```

### 10. Sonic map (`sonic_map.py`)
PCA projection of a library into 2D using eight fast descriptors (centroid,
flatness, zcr, duration, attack, low/mid/high balance). Occupancy grid shows
crowded and empty regions; empty cells are converted back into plain-language
target descriptors such as "bright / noisy / long / air-rich". SVG export is
self-contained.

```bash
python scripts/sonic_map.py map --dir library/sounds --svg map.svg
python scripts/sonic_map.py gaps --library library/index.json --top 8
```

### 11. Size optimiser (`size_optimizer.py`)
Searches codec / bitrate / sample-rate candidates for the smallest encoding
that stays inside a spectral-drift budget and (optionally) hits a loudness
target. Reports real byte savings per clip and falls back to the original if
nothing qualifies. Spectral distance is a proxy — verify critical cues.

```bash
python scripts/size_optimizer.py candidates
python scripts/size_optimizer.py optimise --dir specs_output --target-lufs -18 --out ./mobile
python scripts/size_optimizer.py report ./mobile/size_report.json
```

### 12. Discriminability (`discriminability.py`)
Bark-band + amplitude-envelope + duration distance between cues. Unlike
`dedupe` (same audio re-ingested), this flags **different assets that sound
alike** — e.g. confirm vs cancel — and names the difference that should be
exaggerated.

```bash
python scripts/discriminability.py files confirm.wav cancel.wav
python scripts/discriminability.py pack --dir specs_output
python scripts/discriminability.py matrix --dir specs_output --out matrix.csv
```

## Planning, verification and presentation layer (ten more tools)

### 13. Spectrum allocator (`spectrum_allocator.py`)
Given cues with priorities and co-trigger groups, greedily assigns Bark
frequency slots so important cues do not mask each other, and converts the
allocation into concrete "raise/lower spectral centre" suggestions.

```bash
python scripts/spectrum_allocator.py example
python scripts/spectrum_allocator.py allocate cues.json --out plan.json
python scripts/spectrum_allocator.py report plan.json --out plan.md
```

### 14. Spatial verification (`spatial_verify.py`)
GCC-PHAT ITD estimation on a binaural file, cross-checked against ILD.
`verify` compares to a target azimuth; `sweep` renders known angles through
the project spatializer and reports where the renderer deviates.

```bash
python scripts/spatial_verify.py verify binaural.wav --target -60
python scripts/spatial_verify.py sweep mono.wav --angles -90 -60 -30 0 30 60 90
```

### 15. Runtime memory budget (`memory_budget.py`)
Decoded-PCM residency for a game event table by bus, with over-budget events
and savings from streaming, downsampling or pitch-variant consolidation.
Distinct from `size_optimizer`, which minimises disk bytes.

```bash
python scripts/memory_budget.py analyse events.json --root ./assets --budget-kb 2048
python scripts/memory_budget.py table report.json --out memory.csv
```

### 16. Device response (`device_response.py`)
Simplified transfer curves for phone, laptop, TV, headphones, earbuds and
Bluetooth speakers. `audit` reports band survival; `simulate` renders the
filtered audio. Useful for catching cues that vanish on small speakers.

```bash
python scripts/device_response.py devices
python scripts/device_response.py audit a.wav b.wav --device phone_speaker
python scripts/device_response.py simulate a.wav heard.wav --device tv_speaker
```

### 17. Reverse description (`describe_sfx.py`)
Audio → words → SEDS draft. Turns an unlabelled library into tagged entries,
or a reference clip into a synthesis starting point.

```bash
python scripts/describe_sfx.py describe sfx.wav
python scripts/describe_sfx.py seds sfx.wav --out draft.json
python scripts/describe_sfx.py batch --dir library/sounds --out tags.json
```

### 18. Gain staging (`gain_staging.py`)
Priority → target LUFS mapping across events, with per-clip gain changes and
inversion detection when a low-priority cue is louder than a high-priority
one on the same bus.

```bash
python scripts/gain_staging.py example
python scripts/gain_staging.py plan events.json --root ./assets --out staging.json
python scripts/gain_staging.py table staging.json --out staging.csv
```

### 19. Scorecard (`scorecard.py`)
Composite 0-100 score over integrity, loudness consistency, perceptual
variety, accessibility and byte efficiency, with an SVG radar showing the
weakest axis. A single number for comparing pack releases.

```bash
python scripts/scorecard.py score --dir delivery --radar pack.svg --out score.json
```

### 20. Artefact detector (`artifact_detector.py`)
Finds clipping, DC, truncated high end, spectral holes, over-quantisation,
phase cancellation and dead stereo channels — each with the measurement that
triggered it.

```bash
python scripts/artifact_detector.py scan sfx.wav
python scripts/artifact_detector.py scan --dir delivery --out findings.json
```

### 21. Changelog (`changelog.py`)
Markdown release notes from a semantic pack diff, grouped into added,
removed and changed with human-readable change descriptions.

```bash
python scripts/changelog.py write diff.json --out CHANGELOG.md
python scripts/changelog.py from-dirs old_pack/ new_pack/ --out CHANGELOG.md
```

### 22. Variation audit (`variation_audit.py`)
Checks generated variations against two bounds: below 0.08 they sound
identical (no anti-repetition benefit); above 0.60 they no longer read as the
same asset. Reports the offending pairs.

```bash
python scripts/variation_audit.py audit --dir ./click_vars
python scripts/variation_audit.py table audit.json --out pairs.csv
```

## Runtime, perception and maintenance layer (fourteen more tools)

### 23. Runtime voice scheduling (`voice_scheduler.py`)
Simulates the engine's voice cap before shipping: given an event timeline,
it decides PLAY / DROP / STEAL for every cue under priority, FIFO, LIFO or
group policies, with per-group caps and an age bias. The `planned_events[]`
array is engine-ready — wire its `runtime` field to your audio middleware.

```bash
python scripts/voice_scheduler.py simulate events.json --voices 8 --steal --out plan.json
python scripts/voice_scheduler.py simulate events.json --voices 8 --policy group --max-per-group 3
```

### 24. Transient fidelity (`transient_fidelity.py`)
A cue can keep its LUFS and peak yet lose its punch after OGG/MP3. This
compares rise time, early-energy ratio and peak shift of original vs encoded,
and returns PRESERVED or DEGRADED with a tolerance you control.

```bash
python scripts/transient_fidelity.py original.wav encoded.ogg --out report.json
python scripts/transient_fidelity.py original.wav encoded.ogg --tol 0.25
```

### 25. Bus headroom (`headroom_planner.py`)
Per-file normalisation does not prevent a clipped mix. From each cue's LUFS,
true peak and co-trigger probability, it estimates the RMS sum and the
coherent worst case per bus, recommends a trim and flags buses at risk.

```bash
python scripts/headroom_planner.py plan cues.json --ceiling -1.5 --out plan.json
```

### 26. Accessible captions (`caption_timing.py`)
Turns the mix cue sheet into timed SRT/VTT captions. Labels carry direction
(from the left / front-right / etc.); an importance filter drops background
beds so the captions stay readable.

```bash
python scripts/caption_timing.py cues.json --format srt --out captions.srt
python scripts/caption_timing.py cues.json --format vtt --min-importance 5 --out captions.vtt
```

### 27. Pan law (`pan_law.py`)
Engines disagree on whether centre is -3 dB or 0 dB. `report` prints the
per-channel levels and the level shift a pack mixed under constant power
would suffer; `render` writes a 5-step pan sweep to hear it.

```bash
python scripts/pan_law.py report --law constant_power
python scripts/pan_law.py render --law linear --out sweep.wav
```

### 28. Loudness drift (`loudness_drift.py`)
Compares two pack revisions file-by-file with ffmpeg loudnorm and reports
per-cue drift, aggregate drift and a CREEP verdict — catches the gradual
"every release is a little louder" failure that per-file gates miss.

```bash
python scripts/loudness_drift.py old/ new/ --threshold 1.0 --out drift.json
```

### 29. Room from reference (`room_from_reference.py`)
Measures T20/T30 by Schroeder integration and the tail's spectral balance,
picks the closest room preset and convolves a target cue with a matching IR.
Use when a scene already has reference audio that defines its space.

```bash
python scripts/room_from_reference.py reference.wav --measure-only
python scripts/room_from_reference.py reference.wav cue.wav --out matched.wav
```

### 30. Sample accuracy (`sample_accuracy.py`)
Simulates decimation + requantisation at 22.05/16/8 kHz and scores how much
spectral centroid, bandwidth and onset timing survive. Use before shipping
to mobile or embedded targets that silently resample.

```bash
python scripts/sample_accuracy.py click.wav --rates 48000,22050,16000,8000
```

### 31. Phase coherence (`phase_coherence.py`)
Measures L/R correlation, mono fold-down level loss, out-of-phase windows
and M/S balance, then writes the mono fold for an A/B listen. Catches the
polarity mistakes that vanish on headphones and break phone speakers.

```bash
python scripts/phase_coherence.py stereo.wav --out mono_check.wav
python scripts/phase_coherence.py stereo.wav --report-only
```

### 32. Bark masking budget (`bark_mask_budget.py`)
With critical-band spreading, finds cues that will be swallowed by a louder
neighbour firing at the same time — more precise than a flat "avoid 1–4 kHz"
rule. Returns the masked cue ids and crowded bands.

```bash
python scripts/bark_mask_budget.py cues.json --threshold 8 --out budget.json
```

### 33. Trigger rate limit (`trigger_rate_limit.py`)
Scans an event log for gaps shorter than the perceptual minimum of each
cue family (UI, footstep, impact, coin …) and proposes a cooldown per cue.

```bash
python scripts/trigger_rate_limit.py events.json --default-gap 120 --out limits.json
```

### 34. Exposure dose (`exposure_dose.py`)
NIOSH-style screening of cumulative listening dose from cue level,
repetition count and session length. Reports a risk band and the maximum
safe repeats per hour; advisory, not a medical assessment.

```bash
python scripts/exposure_dose.py events.json --level-db 75 --hours 8 --out dose.json
```

### 35. Quality badge (`quality_badge.py`)
A single self-contained SVG for a README or CI summary combining quality
score, LUFS drift, masking count and licence pass rate. No network or fonts.

```bash
python scripts/quality_badge.py --score 87 --lufs-drift 0.4 --license-pass 12 --license-total 12 --out badge.svg
```

### 36. Repository consistency (`project_check.py`)
Run this after adding a tool, renaming a module or editing the skill package.
It checks the runtime (Python / numpy / ffmpeg), syntax, unused and missing imports, the MCP registry, CLI route targets, the
SKILL.md tool enumeration, the regression baseline constant, workflow-doc
numbering, the `.skill` archive and the installed user-level copy. It is also wired into the
last block of `smoke_test.py` as AQ.

```bash
python scripts/project_check.py
python scripts/project_check.py --json
python scripts/project_check.py --no-copy   # fresh machine, no installed copy
```

## Confidence, calibration and guard layer (fifteen more tools)

### 37. Retrieval confidence (`retrieval_confidence.py`)
Scores how much to trust a library hit: absolute score, top1/top2 margin,
lexical/semantic agreement and query-token coverage. Ambiguous hits are flagged
with a clarifying hint. The `cache` command stores a decision path with the
result so a cached answer stays auditable.

```bash
python scripts/retrieval_confidence.py assess --candidates ranked.json --query "door slam"
python scripts/retrieval_confidence.py cache --dir /tmp/sfx-cache --query "door slam" --set best.wav
```

### 38. Index maintenance (`index_maintenance.py`)
Finds index entries whose file was moved or deleted (orphans), whose content
changed (stale), and on-disk audio never indexed (missing). Emits an action
plan instead of forcing a full rebuild.

```bash
python scripts/index_maintenance.py audit --index library/.search-index.json --dir library --verify-hash
python scripts/index_maintenance.py plan --index library/.search-index.json --dir library --out plan.json
```

### 39. Intent ambiguity (`ambiguity.py`)
Scores how explicitly material, duration, pitch, loudness and emotion were
expressed, then asks only the highest-value clarifying questions. Run before
`nl_to_seds` so defaults do not silently lock in the wrong design.

```bash
python scripts/ambiguity.py "soft click, high pitched, very short" --json
```

### 40. Synthesizability (`synthesizability.py`)
Grades each SEDS entry BLOCKED / APPROXIMATION / ACCEPTABLE with the exact
field at fault — unknown kinds, impossible envelopes, unmapped parameters.
Use it before spending render time.

```bash
python scripts/synthesizability.py grade design.json --strict --out grade.json
```

### 41. Variation constraints (`variation_constraints.py`)
Measures Bark-band and envelope distance between generated variants and flags
TOO_CLOSE (wasted slots) or TOO_FAR (identity lost).

```bash
python scripts/variation_constraints.py check --dir variants --lower 0.08 --upper 0.55
```

### 42. Layer alignment (`layer_alignment.py`)
GCC-PHAT delay and polarity between stacked layers, with per-layer delay and
gain compensation advice. Read-only — never modifies the audio.

```bash
python scripts/layer_alignment.py analyse --dir layers --reference lead.wav --out advice.json
```

### 43. Spatial confidence intervals (`spatial_ci.py`)
Repeats azimuth verification to report mean ± CI rather than a single reading,
and checks that ITD stays stable while ILD grows across distances. Uses the
analytic renderer — reports an `advisory` flag, never claims a measured HRIR.

```bash
python scripts/spatial_ci.py sweep --file spatial.wav --azimuths -60,-30,0,30,60 --repeats 5
python scripts/spatial_ci.py distance --src click.wav --azimuth 40 --distances 1,2,4
```

### 44. Reverb calibration (`reverb_calibration.py`)
Measures the shoebox IR by Schroeder T20/T30 integration, reports requested vs
measured RT60 and suggests a corrected RT60 input.

```bash
python scripts/reverb_calibration.py calibrate --rt60 1.2 --dims 8,6,3
```

### 45. Gate profiles (`gate_profiles.py`)
Versioned release gates — internal / platform / broadcast — in one table.
Runs a measured report against the chosen profile and names failed rules.

```bash
python scripts/gate_profiles.py list
python scripts/gate_profiles.py check --report inspect.json --profile broadcast
```

### 46. Watermark FEC (`watermark_fec.py`)
(3,1) repetition code on the 24-bit payload with majority-vote decode, plus a
real ffmpeg attack sweep (gain / resample / crop / ogg). Enforces the 6-hex
payload length instead of silently truncating.

```bash
python scripts/watermark_fec.py encode --hex DEADBE
python scripts/watermark_fec.py sweep --file marked.wav --hex DEADBE
```

### 47. A/B confidence (`ab_confidence.py`)
Bootstrap 95% CI and a sign test on paired per-file metrics. Marks a change
SIGNIFICANT or INCONCLUSIVE so a 0.3 dB gap is not reported as a win.

```bash
python scripts/ab_confidence.py compare --a before.json --b after.json --key lufs
```

### 48. Benchmark strata (`benchmark_strata.py`)
Grouped MRR by intent category so one weak slice is not hidden by a good
aggregate. Names categories that lag the overall MRR by more than 0.1.

```bash
python scripts/benchmark_strata.py stratify --golden golden.json --min-cases 3
```

### 49. Score explain (`score_explain.py`)
Recomputes the pack score with configurable weights and accounts for every
point deducted per axis, ranked by priority.

```bash
python scripts/score_explain.py explain --axes integrity=95,loudness=70,variety=80,accessibility=60,efficiency=90
```

### 50. Artifact calibration (`artifact_calibration.py`)
Runs the artifact detector over synthetic clean and known-defect control
signals and reports honest true/false-positive rates. Explicitly advisory:
synthetic controls are not a substitute for real mastered audio.

```bash
python scripts/artifact_calibration.py calibrate --out cal.json
```

### 51. Measured data (`measured_data.py`)
Single validated import point for real HRIR / device-response / audiogram
measurements. Provenance (source path + sha256) is recorded with the data;
kinds with no import stay ADVISORY and are never presented as measured.

```bash
python scripts/measured_data.py import --kind device --src device.csv --out device.json
python scripts/measured_data.py status
```
