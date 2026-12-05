# Pro-audio finishing tools

Six deterministic, numpy-only tools for the gap between "a correct clip" and
"a clip placed in a scene, documented for delivery". None needs a model, an
HRTF dataset, a convolution plugin or a commercial license.

## 1. Binaural placement (`spatialize.py`)

Plain stereo pan only changes level. `spatialize` also applies the cues the
ear uses to judge position, so a mono library clip can sit **behind**, **above**
or **far away** instead of merely left/right.

Coordinate convention: `azimuth -90° = hard left`, `+90° = hard right`,
`|azimuth| > 90° = behind`; `elevation` is in degrees; `distance` is metres.

```bash
python scripts/spatialize.py place click.wav --out click_left.wav \
    --azimuth -60 --elevation 15 --distance 2 --room small
python scripts/spatialize.py report click.wav --azimuth 170   # measurements only
python scripts/spatialize.py sweep footsteps.wav --out-dir sweep --steps 7
```

Cue chain:

| Cue | Implementation | Observable in report |
|---|---|---|
| Interaural time delay | fractional delay, max ≈0.22 ms | `itd_ms` (negative = left) |
| Interaural level difference | far-ear low-pass shadow | `ild_db` (positive = left louder) |
| Pinna / elevation | log-frequency resonance shifting with elevation | `elevation_deg` |
| Front/back | notch near 7.8 kHz for rear sources | `azimuth_deg` |
| Distance | gain + frequency-dependent air absorption | `distance_atten_db` |
| Room | discrete wall reflections + diffuse tail | `room` |

`interaural_correlation` falls as the source moves off centre. This is an
approximation, not a measured HRTF: use it for game/UI/VR placement, not for
binaural-folddown-critical music mastering. Same input and parameters produce
byte-identical output.

## 2. Room impulse responses (`reverb_room.py`)

Image-source shoebox model with a Sabine-derived wall reflection coefficient
(`alpha = 0.161 V / (S · RT60)`), a deterministic diffuse tail and FFT
convolution. Presets: `bathroom, small, studio, hall, church, tunnel, basement`.
Custom rooms use `--dims L,W,H` (metres) plus `--rt60`.

```bash
python scripts/reverb_room.py rir --room hall --out hall_ir.wav
python scripts/reverb_room.py apply dry_footstep.wav --out wet.wav \
    --room small --wet 0.25 --dry 1.0
python scripts/reverb_room.py audit dry_footstep.wav --room church
```

`--wet` is a mix ratio; `apply` keeps the whole decay tail (output is longer
than the input) and normalizes to the source peak. Higher `--diffusion` means
more late-field noise; `--max-order` caps image sources (5 is a good default,
large rooms with long RT60 may need more). `rir` writes a reusable 24-bit-style
mono IR; the report includes image-source count, wall absorption and max delay.

## 3. Transient detection (`onset_detect.py`)

Spectral flux plus **rising** energy, adaptive threshold (`mean + sensitivity ·
std`) and non-maximum suppression. Falling edges and hard-cut offsets are
excluded, so one impact gets one marker. Works on a single hit or a whole scene.

```bash
python scripts/onset_detect.py foley_scene.wav --sensitivity 1.0 --min-gap-ms 80
python scripts/onset_detect.py foley_scene.wav --srt foley.srt
python scripts/onset_detect.py foley_scene.wav \
    --cues cues.json --cue-source bank --cue-query "footstep"
python scripts/compose.py cues.json --out footsteps.wav
```

`--cue-source query|bank|library|file` selects what `compose.py` will place at
each detected time; `--cue-query` (or `--cue-file`) supplies the identifier.
Each onset reports `ms` and a normalized `strength`.

## 4. Broadcast metadata (`bwf_meta.py`)

Writes the standard BWF `bext` chunk directly in the RIFF container: no
re-encode, no sample changes. `Description / Originator / OriginatorReference /
OriginationDate / OriginationTime / TimeReference / Version` are preserved.

Because `bext` fields are tiny by specification (32 bytes for the reference),
full provenance lives in a companion 4-byte `sfxp` chunk as JSON:

```bash
python scripts/bwf_meta.py write clip.wav --description "UI confirm" \
    --originator procedural_bank --source procedural_bank \
    --id ui_click_confirm --license commercial_safe \
    --date 2026-12-02 --time 10:00:00 --out clip_bwf.wav
python scripts/bwf_meta.py show clip_bwf.wav
python scripts/bwf_meta.py audit ./delivery --strict
```

Re-running `write` on a tagged file updates only the supplied fields and keeps
previous provenance. `audit --strict` exits non-zero when a WAV lacks `bext` or
a required field, so it can gate a build alongside `license_audit.py` and
`pack_qa.py`. Omitting `--out` edits in place.

## 5. Installation self-check (`doctor.py`)

```bash
python scripts/doctor.py
python scripts/doctor.py --json
```

Checks Python version, numpy, ffmpeg/ffprobe, optional backends, `SKILL.md`,
the curated index, procedural bank, cached audio, script count, MCP tool count
and syntax compilation of every script. Each failed check carries the exact
repair command. Exit code 0 means all **core** checks pass; optional backends
are warnings only. The report never installs or deletes anything, and always
prints how to remove the skill completely.

## 6. Granular texture (`granular.py`)

Deterministic Hann-window grain renderer for creative transformation of one
clip into a texture, not transparent time-stretching.

```bash
python scripts/granular.py stretch hit.wav --out hit_slow.wav --factor 1.5
python scripts/granular.py pitch hit.wav --out hit_low.wav --semitones -5
python scripts/granular.py cloud leaf.wav --out bed.wav \
    --duration 8 --spread 7 --jitter-ms 12 --seed 3
```

`stretch` changes duration at constant pitch; `pitch` shifts pitch while
keeping duration; `cloud` scatters grains with random positions and
transpositions inside `--spread` semitones for ambience beds. Grain/hop size
control the trade-off between smoothness and artefact; a fixed `--seed` yields
byte-identical WAVs. Output is peak-normalized to the source.

## 7. Measured HRTF datasets (`hrtf.py`)

The built-in spatializer (`spatialize.py`) uses analytic ITD/ILD + pinna EQ. For
measured spatialization, install an HRIR dataset as a folder of single-channel
WAV impulse responses plus a `manifest.json`:

```json
{
  "sr": 48000,
  "measured": true,
  "description": "CIPIC subject 003, measured HRIR",
  "positions": [
    {"az": -45, "el": 0, "left": "L_m45_p0.wav", "right": "R_m45_p0.wav"},
    {"az":   0, "el": 0, "left":  "L_p0_p0.wav", "right":  "R_p0_p0.wav"}
  ]
}
```

Point the tools at it with `--dir` or the `SFX_HRTF_DIR` environment variable:

```bash
python scripts/hrtf.py probe --dir /path/to/hrir
python scripts/hrtf.py place mono.wav --out binaural.wav --azimuth -60 \
    --dir /path/to/hrir --interpolate
python scripts/hrtf.py demo --out ./hrir_demo      # SYNTHETIC test set, not measured
```

Any dataset in this format works — convert CIPIC/ARI/LISTEN SOFA files to
left/right HRIR WAVs first (each measurement becomes one pair). Sample rates
are resampled at load. `place` reports the dataset used and interpolation
weights, so provenance stays auditable. With no dataset, the same command
falls back to the analytic renderer and reports `mode: analytic_fallback`.
The `demo` set is explicitly labelled synthetic — it verifies the pipeline
but is **not** a measured HRTF.

## 8. Robust watermark (`robust_watermark.py`)

The original `audio_watermark.py` is intentionally fragile (any re-encode
invalidates it), which is ideal for tamper detection. `robust_watermark.py`
answers a different question — "did this clip come from me?" — using a
24-bit spread-spectrum payload that survives MP3/OGG re-encoding and gain
changes:

```bash
python scripts/robust_watermark.py embed clean.wav tagged.wav --hex 5A3F21
python scripts/robust_watermark.py detect tagged.wav --hex 5A3F21
python scripts/robust_watermark.py detect reencoded.wav --hex 5A3F21
```

Detection returns `confidence` (fraction of 24 bits matching); `>=0.72`
means present. Wrong ids and clean audio score near chance (~0.5 or below).
It is not cryptographic and will not survive heavy time-stretching or mixing.

## 9. Long ambience beds (`ambience_long.py`)

For ambiences longer than the short bank clips, generate a continuous bed
with event layers and a seam crossfade:

```bash
python scripts/ambience_long.py render --preset rain --duration 180 --loop \
    --out rain_3min.wav --seed 7
python scripts/ambience_long.py presets
```

Ten presets (rain/wind/ocean/stream/forest/night/fire/cave/fan/city) combine
coloured noise, slow LFO movement and sparse deterministic events. Same seed
gives byte-identical output. Output is peak-normalized; run
`audio_post.py normalize` for a strict LUFS target.

## 10. DAW interchange (`daw_export.py`)

Hand cue lists to an NLE without manual re-entry:

```bash
python scripts/daw_export.py export cues.json --format fcp7 \
    --out sequence.xml --name my_sequence --fps 24
python scripts/daw_export.py inspect sequence.xml
```

FCP7 XML imports into Premiere Pro, DaVinci Resolve and Final Cut Pro.
`omfcsv` produces a simpler cue sheet for audio-post hand-off.
