# Motion, rhythm, chains and release gates

These twelve tools are offline, deterministic and depend only on numpy (plus
ffmpeg where a decode or loudness pass is required). They close the loop from
a moving source or a beat grid to a signed, gated delivery.

## 1. Moving sources and transitions

| Tool | Input → output | What it solves |
|---|---|---|
| `motion_path.py` | mono clip → binaural stereo WAV + path report | Flyby / orbit / linear / custom keyframe trajectories with radial-velocity Doppler, distance attenuation, head shadow and optional room reflections. |
| `occlusion.py` | clip → filtered clip | Door / wall / head / curtain occlusion with smooth `close`, `open`, `open_close` transitions; optional reverb send. |
| `reverb_zone.py` | clip → clip with a wet tail | Constant-power crossfade between two RIRs (e.g. `studio` → `hall`) for game or VR zone changes. |

```bash
python scripts/motion_path.py car.wav --out flyby.wav --path flyby --duration 3 --closest 1.2
python scripts/motion_path.py drone.wav --out orbit.wav --path orbit --duration 4 --fps 60
python scripts/occlusion.py knock.wav --out behind_door.wav --preset door --transition close --ms 180
python scripts/reverb_zone.py step.wav --out zone.wav --from studio --to hall --cross-ms 400 --wet 0.3
```

`--keys keys.json` accepts `[{"t_ms":0,"azimuth":-80,"distance":6}, ...]`.
Times are normalised to `--duration`, so ms and seconds both work. The
binaural renderer is a physical-cue approximation (ITD/ILD/pinna/early
reflections), not a measured HRTF. The occlusion filter is an overlap-add
time-varying lowpass, not a ray-traced acoustic simulation.

## 2. Rhythm and note export

| Tool | Input → output | What it solves |
|---|---|---|
| `beat_grid.py` | cues JSON/CSV (+ optional audio) → snapped cues + click WAV | Autocorrelation tempo detection (60–200 BPM), grid snapping (`1/4`, `1/8`, `1/16`), accent click track. |
| `midi_export.py` | cues → Type-1 `.mid` | Tempo map, note-off-before-on ordering, velocity from `gain_db`, optional per-id note/velocity map. |
| `cue_sheet.py` | cues → CSV + optional XML | Production cue sheet with `HH:MM:SS.mmm` in/out, description, source, license, notes. |

```bash
python scripts/beat_grid.py cues.json --detect-from guide.wav --grid 1/8 --out-cues snapped.json --click click.wav
python scripts/midi_export.py snapped.json --out cues.mid --bpm 120 --channel 9
python scripts/cue_sheet.py snapped.json --out cues.csv --xml cues.xml --project demo --license commercial_safe
```

Cue input format is either a JSON list / `{"cues": [...]}` or a CSV with a
`ms` / `at_ms` / `time_ms` column. `compose.py` and `video_align.py` also emit
compatible files.

## 3. Deterministic chains and workspace builds

`chain.py` stores a processing recipe as `.sfxchain` JSON. Validation rejects
unknown ops and missing required parameters before any audio is touched.

```json
{"schema":"sfx.chain.v1","ops":[
  {"op":"gain","db":-3},
  {"op":"fade","in_ms":8,"out_ms":40},
  {"op":"lowpass","hz":3000},
  {"op":"echo","delay_ms":120,"feedback":0.25,"mix":0.18},
  {"op":"normalize","lufs":-18,"tp":-1.5}]}
```

```bash
python scripts/chain.py validate chain.json
python scripts/chain.py run src.wav --spec chain.json --out out.wav
python scripts/project_build.py build workspace/ --out pack/ --target game
python scripts/project_build.py build workspace/ --out pack/ --target game   # cache hits
```

Ops: `gain`, `fade`, `trim`, `pad`, `reverse`, `lowpass`, `highpass`, `echo`,
`distortion`, `normalize`. `project_build.py` renders each `.sfxproj` entry
(copied audio, or a design rendered through `compose.py`), optionally applies
a platform loudness target, writes `build.json`, signs the pack and verifies
it. Re-running with unchanged source hashes skips rendering.

`auto_organize.py` is **dry-run by default** and never deletes files:

```bash
python scripts/auto_organize.py raw/ --out sorted/                 # plan only
python scripts/auto_organize.py raw/ --out sorted/ --apply          # copy
python scripts/auto_organize.py raw/ --out sorted/ --apply --mode move --recursive
```

It buckets by duration (`ultra_short/short/medium/ambient`) and spectral
centroid (`dark/neutral/bright`), dedupes by sha256 and writes an
`organize-manifest.json` when applied.

## 4. A/B metrics and the release gate

```bash
python scripts/ab_metrics.py reference.wav candidate.wav
python scripts/release_gate.py pack/ --target youtube --deep --json-out gate.json
```

`ab_metrics.py` treats A as the reference; deltas are B − A. It reports
loudness, true peak, crest, centroid, flatness, duration, similarity and
concrete fix commands. It is objective only — it cannot replace listening.

`release_gate.py` combines:

1. `package_sign.verify` — missing / extra / changed files;
2. `license_audit.audit_delivery` — blocking licence issues;
3. `platform_targets.audit` — loudness and true peak for the chosen target;
4. `pack_qa.audit` — clipping, DC, silence, sample-rate consistency;
5. optional `diagnose` per file with `--deep`.

Verdict is `PASS` / `WARN` / `FAIL`; the report lists each check plus explicit
blockers and warnings. A clean pack needs a signature, a `manifest.csv` with a
license column, embedded provenance tags and files normalised to the target.

## 5. Offline audition browser

```bash
python scripts/library_browser.py --library library/index.json \
  --bank library/procedural_bank.json --out browser.html
python scripts/library_browser.py --extra-dir pack/stems --out stems.html
```

Single self-contained HTML: live text/tag search, license and source filters,
duration sorting, native audio playback, copy-id, and the exact render command
for procedural entries. No network and no timestamps in the output, so the
same inputs always produce the same file.

## Limits

- Spatialisation uses physical cues, not measured HRTFs; occlusion and room
  zones are filter approximations.
- Tempo detection is autocorrelation over spectral flux: clean rhythmic material
  works, dense ambience does not. It reports a confidence value; low confidence
  should be treated as a failure.
- `chain.py normalize` and `project_build.py --target` use ffmpeg loudnorm and
  inherit its short-clip caveats.
- MIDI export carries cue timing and velocity, not sample-accurate audio
  triggering or instrument definitions.
