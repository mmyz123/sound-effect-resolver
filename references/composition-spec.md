# Composition specification

A composition is a deterministic timeline of existing sounds. It does not
synthesize new timbres: each cue resolves to an audio file, which is decoded to
mono, resampled to the design sample rate, gained, faded, repeated and summed.

## Timecode import (SRT / VTT / CSV)

Instead of hand-writing `cues`, you can derive a timeline from subtitles:

```bash
python scripts/compose.py --srt subs.srt --source bank --out foley.wav
python scripts/compose.py --vtt subs.vtt --source query --out foley.wav
python scripts/compose.py --csv cues.csv --source bank --out foley.wav
```

Each subtitle line becomes one cue at its start time; its text is the cue
`value`. Recognized timecodes: SRT `HH:MM:SS,mmm --> HH:MM:SS,mmm`, WebVTT
`HH:MM:SS.mmm` (WEBVTT/NOTE/STYLE headers skipped), and CSV columns
`start_ms,end_ms,text` (or `start,end,text`). For `source=query`, the subtitle
end time also sets the cue `duration` in seconds. `--source` picks
`file|bank|library|query`; `--gain-db`, `--fade-out-ms`, `--gap-ms` apply to
every imported cue.

## Top-level fields

| Field | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | — | Optional label for the composition |
| `sr` | integer | `48000` | Output sample rate in Hz |
| `bits` | integer | `24` | Output PCM depth: `16` or `24` |
| `duration_ms` | number | derived | Fixed output length; otherwise last cue end + 50 ms tail |
| `cues` | array | required | Ordered cue list; at least one entry |

## Cue fields

| Field | Type | Default | Meaning |
|---|---|---|---|
| `source` | string | `file` | `file`, `bank`, `library` or `query` |
| `value` | string | required | File path, bank id/query, library query or free-form requirement |
| `at_ms` | number | `0` | Start offset on the timeline |
| `gain_db` | number | `0` | Linear gain applied before summing |
| `fade_in_ms` | number | `0` | Linear fade at the cue start |
| `fade_out_ms` | number | `0` | Linear fade at the cue end |
| `repeat` | integer | `1` | Number of copies, including the first |
| `gap_ms` | number | `0` | Silence inserted between repeats (ignored when `repeat=1`) |
| `commercial` | boolean | `false` | License gate for `bank` / `library` / `query` |
| `duration` | number | `3` | Requested seconds when `source=query` reaches generation |

`source=file` reads any format ffmpeg can decode (WAV is read with the standard
library). `source=bank` searches the 132 code-as-assets designs; `source=library`
searches the curated index; `source=query` runs the whole resolver, so a
real-world requirement may need a configured connector and can fail.

## Example

```json
{
  "name": "timer_done_sequence",
  "sr": 48000,
  "bits": 24,
  "cues": [
    {"source": "bank", "value": "ui_click_confirm", "at_ms": 0,
     "gain_db": -3, "fade_out_ms": 12},
    {"source": "bank", "value": "ui timer done", "at_ms": 180,
     "repeat": 2, "gap_ms": 220},
    {"source": "file", "value": "./ding.wav", "at_ms": 720, "gain_db": -6}
  ]
}
```

```bash
python scripts/compose.py design.json --out ./timer_done.wav
python scripts/compose.py design.json --out ./timer_done.wav --lufs -16
```

## Guarantees and limits

- Rendering is deterministic: identical designs and inputs give byte-identical WAVs.
- Peaks above −0.01 dBFS are scaled down as a whole; no sample is hard-clipped.
- Cues starting after `duration_ms` are reported in `clipped_cues` and skipped.
- Overlapping cues sum, so set `gain_db` low enough to avoid masking.
- `--lufs` runs the same two-pass EBU R128 normalization as `audio_post.py`.
