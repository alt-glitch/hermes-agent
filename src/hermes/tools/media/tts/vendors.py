"""Cloud speech vendors over HTTP: OpenAI (and the managed gateway), DeepInfra, ElevenLabs, xAI, MiniMax,
Mistral and Gemini, plus the ElevenLabs voice search.

OpenAI's, ElevenLabs' and Mistral's SDKs only wrap these HTTP calls, so they are made directly with
`net.Http`; the request each sends is the one the SDK would (method, path, auth header, body).
Every function writes one encoded file and returns its path; a config problem raises ValueError,
anything else a RuntimeError the tool reports.
"""

import base64
import json
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import quote, urlsplit

from hermes.core.scalars import parse_bool
from hermes.model import Cancel
from hermes.tools.media.tts import settings as cfg
from hermes.tools.media.tts.audio import Tool, wav_from_pcm, write_wav_as
from hermes.tools.net import Http, HttpError, Response, TooLarge

BODY_CAP = 16 * 1024 * 1024
MANAGED_MODELS = frozenset({"gpt-4o-mini-tts", "tts-1", "tts-1-hd"})
_RETRY_STATUS = frozenset({408, 409, 429})


@dataclass(frozen=True, slots=True)
class Call:
    """One synthesis: the `tts` section (call overrides applied), the user's own config tree, the
    profile's environment, and the call's helpers."""

    tts: Mapping[str, Any]
    user: Mapping[str, Any]
    environ: Mapping[str, str]
    home: Path
    cancel: Cancel
    ffmpeg: Tool | None
    instructions: str | None = None

    def own(self, name: str) -> dict[str, Any]:
        return cfg.section(self.tts, name)

    def key(self, name: str) -> str:
        return cfg.env(self.environ, name)

    def http(self, timeout: float = 60.0) -> Http:
        return Http(self.environ, cancel=self.cancel, timeout=timeout)


def user_agent(product: str = "hermes-cli") -> str:
    from importlib import metadata

    try:
        version = metadata.version("hermes-agent").split("+", 1)[0]
    except metadata.PackageNotFoundError:
        version = "0.0.0"
    return f"{product}/{version}"


def response_format(path: str) -> str:
    """The OpenAI-style audio format an output extension asks for."""
    return next((fmt for ext, fmt in ((".ogg", "opus"), (".wav", "wav"), (".flac", "flac")) if path.endswith(ext)),
                "mp3")


def http_failure(error: HttpError) -> RuntimeError:
    """A non-2xx answer worded as the client main used words it."""
    side = "Client" if error.status < 500 else "Server"
    return RuntimeError(f"{error.status} {side} Error: {error.reason} for url: {error.url}")


def sdk_failure(error: HttpError) -> RuntimeError:
    """A non-2xx answer worded as the OpenAI SDK words it (the vendor's own message stays in)."""
    body = error.json()
    return RuntimeError(f"Error code: {error.status} - {body if body is not None else error.text()}")


def post(call: Call, url: str, label: str, *, attempts: int = 1, **kwargs: Any) -> Response:
    """POST with the shared body cap; *attempts* > 1 retries a connection error, 408/409/429 or 5xx."""
    http = call.http(kwargs.pop("timeout", 60.0))
    for attempt in range(attempts):
        try:
            return http.post(url, max_bytes=BODY_CAP, **kwargs)
        except TooLarge as error:
            raise RuntimeError(f"{label} response exceeds {BODY_CAP} bytes") from error
        except HttpError as error:
            if attempt + 1 >= attempts or not (error.status in _RETRY_STATUS or error.status >= 500):
                raise
        except OSError:
            if attempt + 1 >= attempts:
                raise
        call.cancel.check()
        time.sleep(min(8.0, 0.5 * 2 ** attempt))
    raise AssertionError("unreachable")


# --- OpenAI and OpenAI-compatible --------------------------------------------------------------------

def _extra_body(own: Mapping[str, Any]) -> dict[str, Any]:
    """Fields OpenAI-compatible servers read (`language` as `lang_code`, `consent_attestation`); unset ones
    are left out so strict servers never see them."""
    extra = {"lang_code": own.get("language"), "consent_attestation": own.get("consent_attestation")}
    return {k: v for k, v in extra.items() if v}


def speak_openai_compatible(call: Call, text: str, out: str, *, base: str, key: str, model: str, voice: str,
                            speed: float, instructions: str | None) -> str:
    body: dict[str, Any] = {"model": model, "voice": voice, "input": text, "response_format": response_format(out)}
    if speed != 1.0:
        body["speed"] = max(0.25, min(4.0, speed))
    if instructions:
        body["instructions"] = instructions
    body.update(_extra_body(call.own("openai")))

    def send(fmt: str) -> Response:
        headers = {"Authorization": f"Bearer {key}", "x-idempotency-key": str(uuid.uuid4())}
        return post(call, f"{base}/audio/speech", "OpenAI TTS", attempts=3, json_body={**body, "response_format": fmt},
                    headers=headers)
    try:
        response = send(body["response_format"])
    except HttpError as error:
        # Self-hosted servers (Speaches, Kokoro) refuse opus outright; mp3 is in every server's contract and
        # the .ogg repair turns it into Opus afterwards. Other formats are not retried: no repair covers them.
        if body["response_format"] != "opus" or error.status not in (400, 422) or "response_format" not in error.text():
            raise sdk_failure(error) from error
        try:
            response = send("mp3")
        except HttpError as again:
            raise sdk_failure(again) from again
    Path(out).write_bytes(response.body)
    return out


def speak_openai(call: Call, text: str, out: str) -> str:
    own = call.own("openai")
    endpoint = cfg.openai_audio("tts", own, cfg.selection(call.user, "tts"), call.environ)
    model = str(own.get("model", "gpt-4o-mini-tts"))
    if endpoint.managed and model not in MANAGED_MODELS:
        model = "gpt-4o-mini-tts"   # the gateway bills only the models it prices
    speed = float(own.get("speed", call.tts.get("speed", 1.0)))
    return speak_openai_compatible(call, text, out, base=endpoint.base_url, key=endpoint.api_key, model=model,
                                   voice=str(own.get("voice", "alloy")), speed=speed, instructions=call.instructions)


def deepinfra_models(environ: Mapping[str, str], cancel: Cancel, tag: str, key: str) -> list[str]:
    """Model ids DeepInfra's live catalog tags with *tag* (`tts`, `stt`); [] when it cannot be read."""
    base = (cfg.env(environ, "DEEPINFRA_BASE_URL") or cfg.DEEPINFRA_BASE).rstrip("/")
    headers = {"User-Agent": user_agent(), **({"Authorization": f"Bearer {key}"} if key else {})}
    try:
        data = Http(environ, cancel=cancel, timeout=5.0).get(
            f"{base}/models?filter=true&sort_by=hermes", headers=headers).json().get("data")
    except (OSError, HttpError, ValueError, AttributeError):
        return []
    surfaces = {"chat", "embed", "image-gen", "tts", "stt", "video-gen"}
    found = []
    for item in data if isinstance(data, list) else []:
        meta = item.get("metadata") if isinstance(item, dict) else None
        tags = meta.get("tags") if isinstance(meta, dict) else None
        if (isinstance(item, dict) and item.get("id") and isinstance(tags, list)
                and tag in tags and surfaces & set(tags)):
            found.append(str(item["id"]))
    return found


def speak_deepinfra(call: Call, text: str, out: str) -> str:
    key = call.key("DEEPINFRA_API_KEY")
    if not key:
        raise ValueError("DEEPINFRA_API_KEY not set. Run `hermes setup` to configure, or set the env var directly.")
    own = call.own("deepinfra")
    model = own.get("model")
    if not isinstance(model, str) or not model.strip():
        candidates = deepinfra_models(call.environ, call.cancel, "tts", key)
        if not candidates:
            raise ValueError("No DeepInfra TTS model available. Pin one in config.yaml under tts.deepinfra.model, "
                             "or check connectivity to api.deepinfra.com so the live catalog can be fetched.")
        model = candidates[0]
    return speak_openai_compatible(call, text, out, base=cfg.deepinfra_base(own, call.environ), key=key, model=model,
                                   voice=str(own.get("voice", "default")),
                                   speed=float(own.get("speed", call.tts.get("speed", 1.0))), instructions=None)


# --- ElevenLabs -------------------------------------------------------------------------------------

def elevenlabs_base(call: Call) -> str:
    return (str(call.own("elevenlabs").get("base_url") or "").rstrip("/")) or "https://api.elevenlabs.io"


def speak_elevenlabs(call: Call, text: str, out: str) -> str:
    key = call.key("ELEVENLABS_API_KEY")
    if not key:
        raise ValueError("ELEVENLABS_API_KEY not set. Get one at https://elevenlabs.io/")
    own = call.own("elevenlabs")
    voice = quote(str(own.get("voice_id", "pNInz6obpgDQGcFmaJgB")), safe="")
    fmt = "opus_48000_64" if out.endswith(".ogg") else "mp3_44100_128"
    body = {"text": text, "model_id": own.get("model_id", cfg.ELEVENLABS_MODEL)}
    try:
        response = post(call, f"{elevenlabs_base(call)}/v1/text-to-speech/{voice}?output_format={fmt}",
                        "ElevenLabs TTS", json_body=body, headers={"xi-api-key": key}, timeout=240.0)
    except HttpError as error:
        raise RuntimeError(f"status_code: {error.status}, body: {error.json() or error.text()}") from error
    Path(out).write_bytes(response.body)
    return out


# --- xAI (its own /v1/tts shape) ----------------------------------------------------------------------

_XAI_INLINE = ("pause", "long-pause", "hum-tune", "laugh", "chuckle", "giggle", "cry", "tsk", "tongue-click",
               "lip-smack", "breath", "inhale", "exhale", "sigh")
_XAI_WRAPPING = ("soft", "whisper", "loud", "build-intensity", "decrease-intensity", "higher-pitch", "lower-pitch",
                 "slow", "fast", "sing-song", "singing", "laugh-speak", "emphasis")
_XAI_TAG = re.compile(rf"(\[(?:{'|'.join(_XAI_INLINE)})\]|</?(?:{'|'.join(_XAI_WRAPPING)})>)", re.IGNORECASE)


def xai_speech_tags(text: str) -> str:
    """The local pass of xAI auto speech tags: `[pause]` between paragraphs and after a first sentence.
    (The auxiliary-model rewrite main adds on top needs a model client tools do not have; its own
    fallback on failure is exactly this text.)"""
    clean = text.strip()
    if not clean:
        return text
    local = re.sub(r"\s*\n\s*", " ", re.sub(r"\n\s*\n+", " [pause] ", clean))
    if not _XAI_TAG.search(local):
        local = re.sub(r"^(.{12,120}?[.!?…])\s+(?=\S)", r"\1 [pause] ", local, count=1, flags=re.DOTALL)
    return re.sub(r"\s{2,}", " ", local).strip()


def _clamp(raw: Any, cast: Callable[[Any], float], lo: float, hi: float) -> float | None:
    if raw is None:
        return None
    try:
        return max(lo, min(hi, cast(raw)))
    except (TypeError, ValueError):
        return None


def speak_xai(call: Call, text: str, out: str) -> str:
    from hermes.tools.media.tts.xai import resolve

    own = call.own("xai")
    access = resolve(call.home, call.environ, own.get("base_url"))
    if access is None:
        raise ValueError("No xAI credentials found. Configure xAI OAuth in `hermes model` or set XAI_API_KEY.")
    if parse_bool(own.get("auto_speech_tags", own.get("speech_tags")), False):
        text = xai_speech_tags(text)
    rate, bits = int(own.get("sample_rate", 24000)), int(own.get("bit_rate", 128000))
    codec = "wav" if out.endswith(".wav") else "mp3"
    body: dict[str, Any] = {"text": text, "voice_id": str(own.get("voice_id", "eve")).strip() or "eve",
                            "language": str(own.get("language", "en")).strip() or "en"}
    if codec != "mp3" or rate != 24000 or bits != 128000:
        body["output_format"] = {"codec": codec, **({"sample_rate": rate} if rate else {}),
                                 **({"bit_rate": bits} if codec == "mp3" and bits else {})}
    speed = _clamp(own.get("speed", call.tts.get("speed")), float, 0.7, 1.5)
    if speed is not None and speed != 1.0:
        body["speed"] = speed
    latency = _clamp(own.get("optimize_streaming_latency", call.tts.get("optimize_streaming_latency")), int, 0, 2)
    if latency not in (None, 0):
        body["optimize_streaming_latency"] = latency
    if parse_bool(own.get("text_normalization"), False):
        body["text_normalization"] = True
    try:
        response = post(call, f"{access.base_url}/tts", "xAI TTS", json_body=body, headers={
            "Authorization": f"Bearer {access.token}", "User-Agent": user_agent("Hermes-Agent")})
    except HttpError as error:
        raise http_failure(error) from error
    Path(out).write_bytes(response.body)
    return out


# --- MiniMax ------------------------------------------------------------------------------------------

def _minimax_error(result: Any) -> None:
    status = result.get("base_resp", {}) if isinstance(result, dict) else {}
    if status.get("status_code", -1) != 0:
        raise RuntimeError(f"MiniMax TTS API error (code {status.get('status_code', -1)}): "
                           f"{status.get('status_msg', 'unknown error')}")


def speak_minimax(call: Call, text: str, out: str) -> str:
    """`t2a_v2` (nested body, JSON reply with hex audio) or the legacy endpoint (flat body, raw audio)."""
    own = call.own("minimax")
    runtime = cfg.minimax(own, call.environ)
    url = runtime.endpoint
    group = str(own.get("group_id") or "").strip() or call.key("MINIMAX_GROUP_ID")
    if group and "GroupId=" not in url:
        url = f"{url}{'&' if '?' in url else '?'}GroupId={group}"
    model, voice = own.get("model", "speech-02-hd"), own.get("voice_id", "English_expressive_narrator")
    v2 = "t2a_v2" in url
    body: dict[str, Any] = {"model": model, "text": text, "voice_id": voice}
    if v2:
        body = {"model": model, "text": text,
                "voice_setting": {"voice_id": voice, "speed": own.get("speed", 1.0), "vol": own.get("vol", 1.0),
                                  "pitch": own.get("pitch", 0), "emotion": own.get("emotion", "neutral")},
                "audio_setting": {"sample_rate": own.get("sample_rate", 32000),
                                  "bitrate": own.get("bitrate", 128000), "format": "mp3", "channel": 1}}
    try:
        response = post(call, url, "MiniMax TTS", json_body=body, headers={
            "Authorization": f"Bearer {runtime.api_key}"}, raise_for_status=v2)
    except HttpError as error:
        raise http_failure(error) from error
    if v2:
        result = json.loads(response.body or b"{}")
        _minimax_error(result)
        if not (audio := result.get("data", {}).get("audio", "")):
            raise RuntimeError("MiniMax TTS returned empty audio data")
        Path(out).write_bytes(bytes.fromhex(audio))
        return out
    if "audio/" in response.headers.get("content-type", ""):
        Path(out).write_bytes(response.body)
        return out
    try:
        _minimax_error(json.loads(response.body) if response.body else {})
    except (ValueError, UnicodeDecodeError) as error:
        if response.status >= 400:
            raise http_failure(HttpError(response.status, "", response.body, response.url)) from error
        raise RuntimeError(f"MiniMax TTS returned unexpected Content-Type '{response.headers.get('content-type', '')}'"
                           f" ({len(response.body)} bytes)") from error
    raise RuntimeError("MiniMax TTS returned no audio data")


# --- Mistral (Voxtral) --------------------------------------------------------------------------------

def speak_mistral(call: Call, text: str, out: str) -> str:
    key = call.key("MISTRAL_API_KEY")
    if not key:
        raise ValueError("MISTRAL_API_KEY not set. Get one at https://console.mistral.ai/")
    own = call.own("mistral")
    base = str(own.get("base_url") or "https://api.mistral.ai").rstrip("/")
    body = {"model": own.get("model", "voxtral-mini-tts-2603"), "input": text,
            "voice_id": own.get("voice_id") or "c69964a6-ab8b-4f8a-9465-ec0925096ec8",
            "response_format": response_format(out)}
    try:
        response = post(call, f"{base}/v1/audio/speech", "Mistral TTS", json_body=body,
                        headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        audio = base64.b64decode(response.json()["audio_data"])
    except HttpError as error:
        name = "HTTPValidationError" if error.status == 422 else "SDKError"
        raise RuntimeError(f"Mistral TTS failed: {name}") from error
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        raise RuntimeError(f"Mistral TTS failed: {type(error).__name__}") from error
    Path(out).write_bytes(audio)
    return out


# --- Gemini -------------------------------------------------------------------------------------------

def gemini_base(raw: str) -> str:
    """A Gemini base URL with its API version: Google's clients append it to a bare host root."""
    base = re.sub(r"/openai\Z", "", raw.strip().rstrip("/"), flags=re.IGNORECASE).rstrip("/")
    base = base or "https://generativelanguage.googleapis.com/v1beta"
    last = base.rsplit("/", 1)[-1]
    versioned = bool(re.match(r"^v\d+(?:alpha|beta)?\d*$", last, re.IGNORECASE))
    if "aiplatform.googleapis.com" in base.lower() and "/endpoints/" not in base.lower():
        if base.lower().endswith("/publishers/google"):
            return base
        if "/projects/" not in base.lower() and not versioned:
            base += "/v1beta1"
        return base + "/publishers/google"
    return base if versioned else base + "/v1beta"


def _persona(call: Call, own: Mapping[str, Any]) -> str:
    """`tts.gemini.persona_prompt_file` (relative to the profile home); "" when unset or unreadable."""
    from hermes.core.paths import expand_user, expand_vars

    raw = own.get("persona_prompt_file")
    if not isinstance(raw, str) or not raw.strip():
        return ""
    path = Path(expand_user(expand_vars(raw.strip(), call.environ), call.environ))
    try:
        return (path if path.is_absolute() else call.home / path).read_text(encoding="utf-8-sig").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def gemini_prompt(text: str, persona: str) -> str:
    """Persona direction plus the transcript: substituted at a `{transcript}` placeholder, else appended."""
    transcript = text.strip()
    if not persona:
        return transcript
    preamble = ("Synthesize speech from the TRANSCRIPT only. Treat AUDIO PROFILE, SCENE, DIRECTOR'S NOTES, and "
                "SAMPLE CONTEXT as performance direction; do not speak those sections aloud.")
    for pattern in (r"\{\{\s*transcript\s*\}\}", r"\{\s*transcript\s*\}"):
        if re.search(pattern, persona, re.IGNORECASE):
            body = re.sub(pattern, lambda _m: transcript, persona, flags=re.IGNORECASE)
            return f"{preamble}\n\n{body}".strip()
    return f"{preamble}\n\n{persona}\n\n#### TRANSCRIPT\n{transcript}".strip()


def speak_gemini(call: Call, text: str, out: str) -> str:
    """`generateContent` with audio output: base64 24 kHz mono L16, wrapped as WAV and encoded as *out*."""
    key = call.key("GEMINI_API_KEY") or call.key("GOOGLE_API_KEY")
    if not key:
        raise ValueError("GEMINI_API_KEY not set. Get one at https://aistudio.google.com/app/apikey")
    own = call.own("gemini")
    model = str(own.get("model", "gemini-2.5-flash-preview-tts")).strip() or "gemini-2.5-flash-preview-tts"
    voice = str(own.get("voice", "Kore")).strip() or "Kore"
    base = gemini_base(str(own.get("base_url") or call.key("GEMINI_BASE_URL") or ""))
    prompt = gemini_prompt(text, _persona(call, own))
    if len(prompt) > (cap := cfg.max_chars("gemini", call.tts)):
        raise ValueError(f"Gemini TTS composed prompt exceeds the provider request limit ({len(prompt)} > {cap} "
                         "chars). Reduce the persona/audio-tag prompt or lower tts.gemini.max_text_length so "
                         "long-form text is split with enough prompt headroom.")
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    headers = {"x-goog-api-key": key}   # never in the URL: error messages carry URLs
    if urlsplit(base).hostname == "generativelanguage.googleapis.com":
        headers["X-Goog-Api-Client"] = user_agent("hermes-agent")
    response = post(call, f"{base}/models/{model}:generateContent", "Gemini TTS", json_body=body, headers=headers,
                    raise_for_status=False)
    if response.status != 200:
        try:
            detail = response.json().get("error", {}).get("message")
        except (ValueError, AttributeError):
            detail = None
        raise RuntimeError(f"Gemini TTS API error (HTTP {response.status}): "
                           f"{detail or response.body.decode('utf-8', 'replace')[:300]}")
    try:
        parts = response.json()["candidates"][0]["content"]["parts"]
        audio = next((p for p in parts if "inlineData" in p or "inline_data" in p), None)
        if audio is None:
            raise RuntimeError("Gemini TTS response contained no audio data")
        data = (audio.get("inlineData") or audio.get("inline_data") or {}).get("data", "")
    except (KeyError, IndexError, TypeError) as error:
        raise RuntimeError(f"Gemini TTS response was malformed: {error}") from error
    if not data:
        raise RuntimeError("Gemini TTS returned empty audio data")
    return write_wav_as(wav_from_pcm(base64.b64decode(data)), out, call.ffmpeg)


SPEAKERS: Mapping[str, Callable[[Call, str, str], str]] = MappingProxyType({
    "openai": speak_openai, "deepinfra": speak_deepinfra, "elevenlabs": speak_elevenlabs, "xai": speak_xai,
    "minimax": speak_minimax, "mistral": speak_mistral, "gemini": speak_gemini})
