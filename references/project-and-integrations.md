# Project, delivery-integrity and production integrations

Twelve tools that turn a pile of sound files into a versioned, verifiable,
hand-off-ready project. All are offline and deterministic; only
`benchmark_corpus.py download` touches the network, and only after a source is
explicitly registered with a licence and a sha256.

## 1. Game event state machine (`game_events.py`)

`export_profiles.py` builds engine folder trees; `game_events.py` adds the
*playback logic* they were missing. Declare states, transitions and events;
validate the graph, then emit `events.json`, `states.json`, `events.csv`,
`fmod_events.json` and `wwise_events.json`.

```bash
python scripts/game_events.py --example > design.json
python scripts/game_events.py design.json --validate-only
python scripts/game_events.py design.json --out ./game_events
```

Events carry random/sequence/blend containers, avoid-repeat, priority, bus,
pitch and volume ranges, voice limits and cooldown. Validation catches unknown
states/events, duplicate ids, missing entry state, unreachable states and
degenerate variation settings. Nothing is written into a game project.

## 2. One front door (`sfx.py`)

```bash
python scripts/sfx.py list                      # discover all tools
python scripts/sfx.py do "雨夜小巷的声景"        # keyword route to a tool
python scripts/sfx.py help reaper_export        # that tool's own --help
python scripts/sfx.py foley_materials --help    # direct passthrough
```

Discovery reads the first docstring of every script; invocation is a fresh
subprocess, so a broken optional dependency in one tool cannot disable the
others. The MCP equivalent is `sfx_cli`.

## 3. Versioned workspace (`project_workspace.py`)

A `.sfxproj` file records each entry's design, audio, sha256, source, licence
and approval state. Every mutation is copy-on-write with a one-step undo and
named snapshots; a failed write restores the previous bytes.

```bash
python scripts/project_workspace.py init . --name my_game
python scripts/project_workspace.py add . --id hit_01 --audio hit.wav --license commercial_safe --approve
python scripts/project_workspace.py status .
python scripts/project_workspace.py verify .          # missing/changed files
python scripts/project_workspace.py snapshot . --label "v1 approved"
python scripts/project_workspace.py undo .            # dry-run plan
python scripts/project_workspace.py undo . --apply
python scripts/project_workspace.py rollback . --snapshot snap-0001 --apply
```

`rollback`/`undo` print `will_remove` / `will_restore` before applying. Set
`SFX_FIXED_TIME` for byte-identical timestamps in tests.

## 4. Signed delivery (`package_sign.py`)

```bash
python scripts/package_sign.py sign ./delivery --note "v1, approved"
python scripts/package_sign.py verify ./delivery
```

Verdict is `INTACT` or `TAMPERED` with separate `missing`, `extra` and
`changed` lists. Hashing is read-only on the source; signing writes one
manifest. Keep the manifest outside the pack if you do not want it hashed.

## 5. Audible-fault diagnosis (`diagnose.py`)

Rule-based explanation over measured features: clipping, DC, near silence,
click risk, muddy, harsh, boomy, thin, loudness mismatch, true peak and stereo
phase. Each finding carries the numeric evidence and a concrete fix command.

```bash
python scripts/diagnose.py hit.wav --target-lufs -18
```

Advisory only: a flagged clip can still be the right artistic choice.

## 6. Reaper project export (`reaper_export.py`)

```bash
python scripts/reaper_export.py cues.json --out session.rpp
python scripts/reaper_export.py cues.json --out session.rpp --copy-audio
```

Accepts `{tracks:[...]}`, a `cues` array or a flat item list. Emits tracks,
items, position/length/gain and a structurally validated `.RPP`. Audio is
referenced by absolute path unless `--copy-audio` is used.

## 7. Waveform timeline editor (`timeline_editor.py`)

```bash
python scripts/timeline_editor.py ./stems --out timeline.html
```

One self-contained HTML file with inlined waveform peaks: drag on a waveform
to select a region, name it, and export `cues.json` for `compose.py` or
`reaper_export.py`. No CDN, no server, no upload. Copy the referenced audio
next to the HTML for browser playback.

## 8. Reference matching (`reference_match.py`)

```bash
python scripts/reference_match.py ref.wav target.wav --out matched.wav
```

Three wide EQ bands derived from the spectral-band ratios, plus integrated
loudness matching. Honest limit: this is a coarse envelope match, not a learned
EQ inverse; audition before delivery.

## 9. External library import (`import_library.py`)

```bash
python scripts/import_library.py /path/to/pack     # dry-run
python scripts/import_library.py /path/to/pack --apply --license cc0 --source-name vendor_x
python scripts/import_library.py /path/to/pack --apply --copy
```

Scans, hashes and dedupes without touching source files. Unknown licences stay
excluded from commercial results. `--apply` writes the index and keeps a
`.bak`; `--copy` duplicates audio into `library/sounds`.

## 10. Provider control surface (`provider_bridge.py`)

```bash
python scripts/provider_bridge.py list
python scripts/provider_bridge.py check
python scripts/provider_bridge.py generate "低沉的金属撞击" --out hit.wav
python scripts/provider_bridge.py generate "field recording" --out hit.wav --realistic
```

`check` reports which connectors are configured and which licenses permit
commercial use. A `--realistic` request with no configured connector returns
`REALISTIC_PROVIDER_NOT_CONFIGURED` and never silently substitutes offline
synthesis. Provider probe chatter is suppressed so stdout stays JSON-clean.

## 11. External evaluation corpus (`benchmark_corpus.py`)

```bash
python scripts/benchmark_corpus.py init ./corpus
python scripts/benchmark_corpus.py add-source ./corpus --url https://... --license CC0 --sha256 <64 hex>
python scripts/benchmark_corpus.py download ./corpus
python scripts/benchmark_corpus.py add-local ./corpus --audio a.wav --query "rain" --expected-id ambient_rain --license cc0
python scripts/benchmark_corpus.py build ./corpus --out eval.csv
python scripts/benchmark_corpus.py run ./corpus
```

Only `cc0` / public-domain sources are accepted for download; sha256 is checked
before a file is kept, and a mismatch is removed. `run` reports external
top-1/top-3 separately from the internal golden set — no mixing the two into a
single misleading number.

## 12. Material-driven foley (`foley_materials.py`)

```bash
python scripts/foley_materials.py list
python scripts/foley_materials.py render --out step.wav --surface metal --action footstep --force 0.8 --shoe boot --seed 7
python scripts/foley_materials.py sweep --out-dir variants --axis force --values 0.3 0.6 0.9
```

Eight surfaces × five actions × four shoes × continuous force × seed. The
result is a designed texture, not a field recording; sweeps are byte-identical
for the same parameters.

## Recommended chain

```bash
python scripts/sfx.py do "雨夜小巷脚步"                  # route
python scripts/soundscape.py "雨夜 小巷 脚步" --out ./scene
python scripts/project_workspace.py init ./scene --name rain_alley
python scripts/project_workspace.py add ./scene --id mix --audio ./scene/mix.wav
python scripts/diagnose.py ./scene/mix.wav --target-lufs -18
python scripts/reaper_export.py ./scene/design.json --out ./scene/session.rpp
python scripts/timeline_editor.py ./scene --out ./scene/timeline.html
python scripts/platform_targets.py normalize ./scene/mix.wav --out ./scene/delivery.wav --target youtube
python scripts/package_sign.py sign ./scene --note "rain alley v1"
```
