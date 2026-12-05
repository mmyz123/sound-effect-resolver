"""Generation providers for the sound-effect-resolver fallback layer.

All providers share the interface: generate(prompt, duration, samples) -> list[path].

Provider / license summary:
  LocalAudioGen  -> open-source (cc-by-nc-4.0)    | no API key        | non-commercial
  OfflineSynth  -> zero-dep stdlib placeholders   | no deps / no key  | non-commercial (fallback only)
  ElevenLabs    -> royalty_free (per plan)        | ELEVENLABS_API_KEY | commercial-ok
  Sonilo        -> commercial_safe (Shutterstock) | SONILO_API_KEY   | commercial-ok
  MGLC (芒果灵创) -> depends on your plan (default commercial_safe) | local CLI | commercial-ok
  Connector (AE互联 etc.) -> aggregated model terms (default commercial_safe) | CLI bridge | commercial-ok

Auto (non-commercial) prefers LocalAudioGen, but if audiocraft/torch is not
installed it transparently falls back to OfflineSynth so the generate path never
hard-fails on a bare Python install.

Heavy deps (torch/audiocraft) are imported lazily inside the local provider so the
library-matching path never requires them. The connector/MGLC providers shell out to
a user-supplied command (env or constructor), so the exact subcommand can be tuned to
your installed tool without editing this file.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

# Make sibling scripts importable (download_samples lives in the same dir).
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _prompt_key(prompt: str) -> str:
    """Stable short key for a prompt.

    Python's built-in hash() is randomized per process (PYTHONHASHSEED), so using
    it for temp filenames AND — critically — for the offline synth's seed means
    the same requirement produces different audio on every run. A digest makes
    generation reproducible and cache-friendly.
    """
    return hashlib.sha256((prompt or "").encode("utf-8")).hexdigest()[:12]


class SoundProvider:
    def generate(self, prompt: str, duration: float = 5.0, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        raise NotImplementedError


class LocalAudioGenProvider(SoundProvider):
    """Open-source text-to-sound via Meta AudioGen (facebook/audiogen-medium).

    Requires: pip install audiocraft torch torchaudio  (GPU recommended; CPU works, slow)
    Output: 16 kHz WAV.
    """

    def __init__(self, model_name: str = "facebook/audiogen-medium"):
        from audiocraft.models import AudioGen
        from audiocraft.data.audio import audio_write
        self._audio_write = audio_write
        self.model = AudioGen.get_pretrained(model_name)
        self.sample_rate = self.model.sample_rate

    def generate(self, prompt: str, duration: float = 5.0, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        self.model.set_generation_params(duration=duration)
        wavs = self.model.generate([prompt] * samples)
        paths = []
        for i, one in enumerate(wavs):
            name = os.path.join(tempfile.gettempdir(), f"audiogen_{_prompt_key(prompt)}_{i}")
            self._audio_write(name, one.cpu(), self.sample_rate,
                              strategy="loudness", loudness_compressor=True)
            paths.append(name + ".wav")
        return paths


# ---------------------------------------------------------------------------
# stdlib HTTP helpers (no `requests` needed for the realistic-API route)
# ---------------------------------------------------------------------------

def _post_json(url, headers, body, timeout=180):
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get("Content-Type", "")


def _post_multipart(url, headers, fields, timeout=180):
    boundary = "----sfx" + uuid.uuid4().hex
    chunks = []
    for k, v in fields.items():
        chunks.append(("--" + boundary + "\r\n"
                       'Content-Disposition: form-data; name="%s"\r\n\r\n' % k
                       + str(v) + "\r\n").encode("utf-8"))
    chunks.append(("--" + boundary + "--\r\n").encode("utf-8"))
    req = urllib.request.Request(
        url, data=b"".join(chunks),
        headers=dict(headers, **{"Content-Type": "multipart/form-data; boundary=" + boundary}),
        method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), r.headers.get("Content-Type", "")


def _json_path(obj, path):
    cur = obj
    for part in (path or "").split("."):
        if not part:
            continue
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
        if cur is None:
            return None
    return cur


def _save_audio(data, content_type, path, url_field=None):
    """Write binary audio (or download a JSON `result` URL) to `path`."""
    if "json" in (content_type or "").lower():
        j = json.loads(data.decode("utf-8", "replace"))
        if isinstance(j, dict):
            url = (_json_path(j, url_field) if url_field else None) \
                or j.get("audio_url") or j.get("url") or _json_path(j, "result.url")
            if not isinstance(url, str):
                raise RuntimeError("JSON response has no audio URL: %s" % str(j)[:200])
            with urllib.request.urlopen(url, timeout=180) as r:
                data = r.read()
    with open(path, "wb") as f:
        f.write(data)
    return path


class ElevenLabsProvider(SoundProvider):
    """Realistic SFX via ElevenLabs Sound Effects API.

    POST https://api.elevenlabs.io/v1/sound-generation
      xi-api-key, JSON {text, model_id, duration_seconds[0.5..30],
                        prompt_influence[0..1], output_format}
    Free tier has NO commercial licence — check your plan before shipping.
    """

    license = "royalty_free"
    name = "elevenlabs"

    def __init__(self, api_key: str = None, model_id: str = None,
                 prompt_influence: float = 0.3, output_format: str = "mp3_44100_128"):
        self.api_key = api_key or os.environ.get("ELEVENLABS_API_KEY")
        if not self.api_key:
            raise RuntimeError("ELEVENLABS_API_KEY not set")
        self.model_id = model_id or os.environ.get("ELEVENLABS_MODEL", "eleven_text_to_sound_v2")
        self.prompt_influence = prompt_influence
        self.output_format = output_format

    def generate(self, prompt: str, duration: float = None, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        url = "https://api.elevenlabs.io/v1/sound-generation"
        headers = {"xi-api-key": self.api_key, "Content-Type": "application/json"}
        paths = []
        for i in range(samples):
            body = {"text": prompt, "model_id": self.model_id,
                    "output_format": self.output_format,
                    "prompt_influence": self.prompt_influence}
            if duration:
                if duration < 0.5 or duration > 30:
                    raise ValueError("ElevenLabs duration_seconds must be 0.5-30")
                body["duration_seconds"] = round(float(duration), 2)
            data, ctype = _post_json(url, headers, body)
            ext = "mp3" if "mp3" in self.output_format else (
                "wav" if "wav" in self.output_format else "audio")
            p = os.path.join(tempfile.gettempdir(),
                             "elevenlabs_%s_%d.%s" % (_prompt_key(prompt), i, ext))
            paths.append(_save_audio(data, ctype, p))
        return paths


class StabilityProvider(SoundProvider):
    """Stable Audio via Stability AI v2beta text-to-audio (multipart)."""

    license = "royalty_free"
    name = "stability"

    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.environ.get("STABILITY_API_KEY")
        if not self.api_key:
            raise RuntimeError("STABILITY_API_KEY not set")

    def generate(self, prompt: str, duration: float = 5.0, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        url = "https://api.stability.ai/v2beta/audio/text-to-audio"
        headers = {"authorization": "Bearer " + self.api_key, "Accept": "audio/mpeg"}
        paths = []
        for i in range(samples):
            fields = {"prompt": prompt, "output_format": "mp3",
                      "duration": max(1, min(30, int(round(duration))))}
            model = os.environ.get("STABILITY_MODEL")
            if model:
                fields["model"] = model
            data, ctype = _post_multipart(url, headers, fields)
            p = os.path.join(tempfile.gettempdir(),
                             "stability_%s_%d.mp3" % (_prompt_key(prompt), i))
            paths.append(_save_audio(data, ctype, p, url_field="result"))
        return paths


class HttpAudioProvider(SoundProvider):
    """Generic JSON/multipart HTTP connector, configured entirely by env.

    This is the escape hatch for any provider or connector that exposes an
    HTTP endpoint: no code change is needed to add another vendor.

      SFX_HTTP_URL           required endpoint
      SFX_HTTP_MODE          json (default) | multipart
      SFX_HTTP_KEY           optional API key
      SFX_HTTP_KEY_HEADER    default Authorization
      SFX_HTTP_KEY_PREFIX    default "Bearer "
      SFX_HTTP_BODY          JSON template, {prompt} / {duration} substituted
      SFX_HTTP_RESPONSE      binary (default) | url
      SFX_HTTP_URL_FIELD     dotted path to audio URL in JSON response
      SFX_HTTP_OUT_EXT       output extension (default mp3)
    """

    license = "commercial_safe"
    name = "http"

    def __init__(self, url: str = None):
        self.url = url or os.environ.get("SFX_HTTP_URL")
        if not self.url:
            raise RuntimeError("SFX_HTTP_URL not set")
        self.mode = os.environ.get("SFX_HTTP_MODE", "json").lower()
        self.key = os.environ.get("SFX_HTTP_KEY")
        self.key_header = os.environ.get("SFX_HTTP_KEY_HEADER", "Authorization")
        self.key_prefix = os.environ.get("SFX_HTTP_KEY_PREFIX", "Bearer ")
        self.body_tpl = os.environ.get("SFX_HTTP_BODY", '{"prompt":"{prompt}","duration":{duration}}')
        self.response = os.environ.get("SFX_HTTP_RESPONSE", "binary").lower()
        self.url_field = os.environ.get("SFX_HTTP_URL_FIELD")
        self.ext = os.environ.get("SFX_HTTP_OUT_EXT", "mp3").lstrip(".")

    def generate(self, prompt: str, duration: float = 5.0, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        headers = {"Accept": "application/json" if self.response == "url" else "audio/*"}
        if self.key:
            headers[self.key_header] = self.key_prefix + self.key
        paths = []
        for i in range(samples):
            if self.mode == "multipart":
                fields = json.loads(self.body_tpl.replace("{prompt}", prompt)
                                    .replace("{duration}", str(round(float(duration), 2))))
                data, ctype = _post_multipart(self.url, headers, fields)
            else:
                body = json.loads(self.body_tpl.replace("{prompt}", json.dumps(prompt)[1:-1])
                                  .replace("{duration}", str(round(float(duration), 2))))
                data, ctype = _post_json(self.url, headers, body)
            p = os.path.join(tempfile.gettempdir(),
                             "http_sfx_%s_%d.%s" % (_prompt_key(prompt), i, self.ext))
            paths.append(_save_audio(data, ctype, p, self.url_field))
        return paths


class SoniloProvider(SoundProvider):
    """Commercial-safe SFX via Sonilo (Shutterstock-licensed). Async + poll."""

    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.environ.get("SONILO_API_KEY")
        if not self.api_key:
            raise RuntimeError("SONILO_API_KEY not set")

    def generate(self, prompt: str, duration: float = 5.0, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        import requests
        base = "https://api.sonilo.com/v1"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        paths = []
        for i in range(samples):
            r = requests.post(
                f"{base}/text-to-sfx", headers=headers,
                files={
                    "prompt": (None, prompt),
                    "duration": (None, str(int(duration))),
                    "audio_format": (None, "wav"),
                },
                timeout=120,
            )
            r.raise_for_status()
            task_id = r.json()["task_id"]
            sfx_url = self._poll(base, headers, task_id)
            data = requests.get(sfx_url, timeout=120).content
            p = os.path.join(tempfile.gettempdir(), f"sonilo_{_prompt_key(prompt)}_{i}.wav")
            with open(p, "wb") as f:
                f.write(data)
            paths.append(p)
        return paths

    @staticmethod
    def _poll(base, headers, task_id, max_wait: int = 180):
        import requests
        deadline = time.time() + max_wait
        while time.time() < deadline:
            t = requests.get(f"{base}/tasks/{task_id}", headers=headers, timeout=60).json()
            if t["status"] == "succeeded":
                return t["sfx"]["url"]
            if t["status"] == "failed":
                raise RuntimeError(f"Sonilo task {task_id} failed")
            time.sleep(2)
        raise TimeoutError(f"Sonilo task {task_id} timed out")


class CLIProvider(SoundProvider):
    """Base for CLI-bridge providers (local CLI or connector bridge).

    Subclasses set `_CMD` (a template with {cmd},{prompt},{duration},{out}) and
    override `license` / `name`. The command is invoked via shell, so only point
    it at trusted binaries and avoid passing untrusted prompt text in shared envs.
    """

    _CMD = '{cmd} --prompt "{prompt}" --duration {duration} --out "{out}"'
    license = "commercial_safe"
    name = "cli"

    def __init__(self, cmd: str = None):
        self.cmd = cmd or os.environ.get(f"{self.name.upper()}_CMD")
        if not self.cmd:
            raise RuntimeError(
                f"{self.name.upper()}_CMD not set. Point it at your "
                f"'{self.name}' CLI/bridge command."
            )

    def generate(self, prompt: str, duration: float = 5.0, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        paths = []
        for i in range(samples):
            out = os.path.join(tempfile.gettempdir(), f"{self.name}_{_prompt_key(prompt)}_{i}.wav")
            command = self._CMD.format(
                cmd=self.cmd,
                prompt=prompt.replace('"', "'"),
                duration=int(duration),
                out=out,
            )
            subprocess.run(command, shell=True, check=True, timeout=300)
            if not os.path.exists(out):
                raise RuntimeError(f"{self.name} produced no file: {out}")
            paths.append(out)
        return paths


class MGLCProvider(CLIProvider):
    """Local CLI bridge to 芒果灵创 (mglc) for music/sfx/dubbing generation.

    Requires the mglc CLI on PATH or `MGLC_CMD` set. The default `_CMD` template
    is a reasonable guess — adjust it to match your installed mglc version's
    actual subcommand/flags. License depends on your mglc plan (default
    commercial_safe).
    """

    _CMD = '{cmd} generate --type sfx --prompt "{prompt}" --duration {duration} --out "{out}"'
    license = "commercial_safe"
    name = "mglc"


class ConnectorProvider(CLIProvider):
    """Generic CLI bridge to a WorkBuddy connector (e.g. AE互联·全网工具).

    For AE互联 the Agent normally calls the connector directly (key托管，不落本地);
    this provider is for scripted/headless use. Set `CONNECTOR_CMD` to your
    bridge command. License follows the aggregated model terms (commercial_safe).
    """

    _CMD = '{cmd} --prompt "{prompt}" --duration {duration} --out "{out}"'
    license = "commercial_safe"
    name = "connector"


class OfflineSyntheticProvider(SoundProvider):
    """Zero-dependency fallback used when no heavy/API provider is available.

    Synthesizes a scene-appropriate procedural WAV with the stdlib only, reusing
    download_samples._synth_scene so the timbre matches the bundled placeholders.
    License is non_commercial (cc-by-nc equivalent): use for prototyping only,
    never as a shipped commercial asset.
    """

    license = "non_commercial"
    name = "offline"

    def __init__(self):
        # Lazy import so this module still loads even if download_samples is absent.
        from download_samples import _synth_scene
        self._synth = _synth_scene

    def generate(self, prompt: str, duration: float = 1.0, samples: int = 1,
                 sr: int = 22050, loudness: float = 1.0):
        paths = []
        for i in range(samples):
            entry = {
                "id": "offline_{}_{}".format(_prompt_key(prompt), i),
                "prompt": prompt,
                "keywords": [prompt],
                "sceneTags": [],
                "duration": duration,
            }
            out = os.path.join(
                tempfile.gettempdir(),
                "offline_{}_{}.wav".format(_prompt_key(prompt), i),
            )
            self._synth(out, entry, duration, sr=sr, loudness=loudness)
            paths.append(out)
        return paths


# Requests that procedural synthesis fundamentally cannot satisfy (real-world
# texture, voices, long ambience, cinematic foley). These must route to a
# realistic provider or fail loudly — never silently return a sine sweep.
REALISTIC_CUES = [
    "rain on", "metal roof", "thunder", "creature", "monster", "crowd",
    "voice", "speech", "human", "footsteps on", "cinematic", "foley",
    "realistic", "photoreal", "field recording", "ambience bed", "30 second",
    "雨打", "铁皮", "雷声", "怪物", "怪兽", "人群", "人声", "说话",
    "对白", "脚步声", "电影级", "拟音", "真实感", "实录", "环境底噪",
]


def needs_realistic(prompt: str) -> bool:
    """True when a requirement needs real-world audio, not a procedural stand-in."""
    text = (prompt or "").lower()
    return any(cue.lower() in text for cue in REALISTIC_CUES)


def available_realistic_provider():
    """Return (name, env_hint) for the first configured realistic connector."""
    if os.environ.get("ELEVENLABS_API_KEY"):
        return "elevenlabs", "ELEVENLABS_API_KEY"
    if os.environ.get("STABILITY_API_KEY"):
        return "stability", "STABILITY_API_KEY"
    if os.environ.get("SONILO_API_KEY"):
        return "sonilo", "SONILO_API_KEY"
    if os.environ.get("SFX_HTTP_URL"):
        return "http", "SFX_HTTP_URL"
    if os.environ.get("CONNECTOR_CMD") or os.environ.get("MGLC_CMD"):
        return "connector", "CONNECTOR_CMD/MGLC_CMD"
    return None, None


def get_provider(name: str = "auto", commercial: bool = False,
                 realistic: bool = False) -> SoundProvider:
    """Resolve a provider by name (or 'auto') and the commercial flag.

    Auto rules:
      - realistic=False, non-commercial -> LocalAudioGen when installed, else
        the offline stdlib synthesizer (never hard-fails on a bare install).
      - realistic=True -> a configured realistic connector/API. If none is
        configured, raise with an actionable message instead of pretending a
        procedural placeholder satisfies the requirement.
      - commercial -> Sonilo/ElevenLabs/HTTP connector, else raise.
    """
    if name in ("stability", "stable-audio", "stable_audio"):
        return StabilityProvider()
    if name in ("http", "connector-http", "custom"):
        return HttpAudioProvider()

    if realistic and name == "auto":
        chosen, env = available_realistic_provider()
        if not chosen:
            raise RuntimeError(
                "Realistic audio needs a configured connector. Set one of "
                "ELEVENLABS_API_KEY / STABILITY_API_KEY / SONILO_API_KEY / "
                "SFX_HTTP_URL / CONNECTOR_CMD, then retry (see "
                "references/connectors.md). Procedural synthesis cannot "
                "deliver real-world texture. For a prototype, drop --realistic."
            )
        print(json.dumps({"realistic_route": chosen, "configured_by": env}),
              file=sys.stderr)
        return get_provider(chosen, commercial=commercial, realistic=False)

    if name in ("audiogen", "local"):
        return LocalAudioGenProvider()
    if name == "elevenlabs":
        return ElevenLabsProvider()
    if name == "sonilo":
        return SoniloProvider()
    if name == "mglc":
        return MGLCProvider()
    if name in ("connector", "ae-connect", "aeconnect"):
        return ConnectorProvider()
    if name in ("offline", "synthetic"):
        return OfflineSyntheticProvider()

    # auto
    if commercial:
        chosen, _env = available_realistic_provider()
        if chosen:
            return get_provider(chosen, commercial=False, realistic=False)
        raise RuntimeError(
            "Commercial use needs a commercial provider. Set SONILO_API_KEY / "
            "ELEVENLABS_API_KEY / STABILITY_API_KEY / SFX_HTTP_URL / "
            "CONNECTOR_CMD, or relax --commercial. Open-source models are "
            "non_commercial (cc-by-nc)."
        )
    # non-commercial auto: open-source AudioGen if available, else offline synth.
    try:
        return LocalAudioGenProvider()
    except Exception as e:  # noqa: BLE001 - any import/model-load failure
        print(json.dumps({"provider_fallback": "offline_synthetic",
                          "reason": str(e)}), file=sys.stderr)
        return OfflineSyntheticProvider()
