# Realistic audio connectors

Procedural synthesis is deterministic, offline and license-clean, but it cannot
produce a real recording of rain on a metal roof, a human voice, or cinematic
foley. Those requests must go to a realistic provider. The resolver detects such
requests automatically (Chinese and English cues) and **fails loudly** when no
connector is configured, instead of silently returning a placeholder.

```bash
# Automatic: "rain on a metal roof" / "电影级脚步声" triggers the realistic route
python scripts/resolve.py "rain on a metal roof" --duration 8 --output rain.wav

# Explicit flag, and explicit provider
python scripts/resolve.py "realistic dog bark" --realistic --provider elevenlabs
python scripts/get_sfx.py "雨打铁皮屋顶" --realistic --out-dir ./sfx
```

Cues include: `rain on`, `metal roof`, `thunder`, `creature`, `crowd`, `voice`,
`foley`, `cinematic`, `realistic`, `field recording`, `雨打`, `铁皮`, `雷声`,
`人声`, `对白`, `脚步声`, `电影级`, `拟音`, `实录`. Disable with `--no-realistic`.

## Provider priority (auto)

`ELEVENLABS_API_KEY` → `STABILITY_API_KEY` → `SONILO_API_KEY` → `SFX_HTTP_URL`
→ `CONNECTOR_CMD` / `MGLC_CMD`.

| Provider | Env | Endpoint / license note |
|---|---|---|
| ElevenLabs | `ELEVENLABS_API_KEY`, optional `ELEVENLABS_MODEL` | `POST https://api.elevenlabs.io/v1/sound-generation`; `eleven_text_to_sound_v2` (default) or `v3`; duration 0.5–30 s; `prompt_influence` 0–1. **Free plan has no commercial licence** — Starter+ required for commercial use. |
| Stable Audio | `STABILITY_API_KEY`, optional `STABILITY_MODEL` | `POST https://api.stability.ai/v2beta/audio/text-to-audio` (multipart: prompt, output_format, duration). Free tier is personal-use only; check the plan's revenue cap for commercial use. |
| Sonilo | `SONILO_API_KEY` | Shutterstock-licensed, async task + poll; commercial-safe per plan. |
| Generic HTTP | `SFX_HTTP_URL` + the variables below | Any vendor/connector exposing an HTTP endpoint. No code change needed. |
| CLI bridge | `CONNECTOR_CMD` / `MGLC_CMD` | Shells out to a trusted local CLI. License follows the vendor plan. |

## Generic HTTP connector configuration

```bash
export SFX_HTTP_URL="https://your-vendor.example/v1/sfx"
export SFX_HTTP_MODE="json"                 # json (default) | multipart
export SFX_HTTP_KEY="..."                   # optional
export SFX_HTTP_KEY_HEADER="Authorization"  # optional
export SFX_HTTP_KEY_PREFIX="Bearer "        # optional
export SFX_HTTP_BODY='{"text":"{prompt}","duration_seconds":{duration}}'
export SFX_HTTP_RESPONSE="binary"           # binary (default) | url
export SFX_HTTP_URL_FIELD="result.url"      # dotted path when response is JSON
export SFX_HTTP_OUT_EXT="mp3"
```

`{prompt}` is JSON-escaped before substitution; `{duration}` is a number. When
`SFX_HTTP_RESPONSE=url`, the response is parsed as JSON and the audio is fetched
from the field named by `SFX_HTTP_URL_FIELD` (fallbacks: `audio_url`, `url`,
`result.url`). The downloaded bytes are written as-is — always verify the file
with `inspect_audio.py check` before shipping.

## Verification after a connector call

```bash
python scripts/inspect_audio.py describe out.wav
python scripts/inspect_audio.py check out.wav --lufs -18 --tol 2 --max-tp -1.5
```

Licence and cost are the caller's responsibility: these APIs bill per character
or per second, and free tiers commonly prohibit commercial use. Keep the
returned provider name and licence from the resolver JSON with the asset record.

## Removal

No package is installed by these routes (stdlib `urllib` only). Unsetting the
environment variables above disables them completely; deleting the skill
directory removes all code. See `references/cleanup.md`.
