"""The `elevenlabs_sound_effect` tool: a text description in, an audio file in the profile out.

One call is one `POST {api_base_url}/v1/sound-generation?output_format=<fmt>` with the `xi-api-key` header
and `{text, loop, model_id, duration_seconds?, prompt_influence?}`; ElevenLabs answers with the audio bytes
(https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert). The file is saved under
`<profile>/cache/generated/audio/`, a folder the gateway sends `MEDIA:` files from, and the result carries
the `MEDIA:<path>` line the model puts in its reply.

Every call is billed, so anything that would waste one (a bad argument, an endpoint that would carry the key
in cleartext, a malformed key) is refused before the request goes out. Settings and the key are read on
every call: a gateway serving several profiles answers each with its own.
"""

import datetime
import ipaddress
import json
import math
import re
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

import httpx
from hermes_plugin import Plugin, ToolCall, ToolError

from . import audio_length, library

KEY = "ELEVENLABS_API_KEY"
SETTINGS = "plugins.entries.elevenlabs-sound-effects.settings"
MODELS = ("eleven_text_to_sound_v2", "eleven_text_to_sound_v3")
# The output_format choices and the container each one is (ElevenLabs' opus is Ogg Opus). The gateway
# sends every one of these extensions as audio.
EXTENSIONS = {"mp3_44100_128": "mp3", "mp3_44100_192": "mp3", "opus_48000_128": "opus",
              "opus_48000_192": "opus", "wav_44100": "wav", "wav_48000": "wav"}
DEFAULT_BASE_URL = "https://api.elevenlabs.io"
MIN_SECONDS, MAX_SECONDS = 0.5, 30.0
MAX_PROMPT_CHARS = 450  # ElevenLabs answers a longer text with HTTP 400, on v2 and v3 alike
READ_TIMEOUT = 60.0
DEADLINE = 180.0
MAX_AUDIO_BYTES = 50 * 1024 * 1024  # 30 s of 48 kHz WAV is about 6 MB; this only stops a runaway endpoint

# Without this, models retried an unanswered call three or four times (seven to nine minutes of waiting).
NO_RETRY = "Retrying right away will not help: tell the user and let them decide when to try again."
KEYS_URL = "https://elevenlabs.io/app/settings/api-keys"
# By ElevenLabs' `detail.status`: a 401 can be a bad key, a missing permission or no credits, each fixed
# differently. Then by HTTP status when ElevenLabs sent no status of its own.
DETAIL_HINTS = {
    "invalid_api_key": f" (ELEVENLABS_API_KEY is not a valid ElevenLabs key; create one at {KEYS_URL})",
    "missing_permissions": f" (enable Sound Effects access for this API key at {KEYS_URL})",
    "quota_exceeded": " (the ElevenLabs account is out of credits)",
}
STATUS_HINTS = {401: " (check ELEVENLABS_API_KEY and your plan's remaining credits)",
                429: " (rate limited or out of credits; try again later)"}
# Models wrote "about 1 second" into the prompt instead of setting duration_seconds (4 of 14 live turns),
# paying the automatic-length rate and then regenerating. Timing inside a sound ("a beep every 2 seconds")
# matches too; that costs one retry with a duration, which such a call should carry anyway.
LENGTH_IN_PROMPT = re.compile(r"\b\d+(?:\.\d+)?\s*-?\s*(?:secs?|seconds?)\b", re.IGNORECASE)


class Refused(Exception):
    """ElevenLabs answered, but over the size cap or past the deadline."""


def available(plugin: Plugin) -> bool:
    """The tool is offered while the profile has a key."""
    return bool((plugin.secret(KEY) or "").strip())


@dataclass(frozen=True, slots=True)
class Request:
    base_url: str
    output_format: str
    body: dict[str, Any]

    @property
    def extension(self) -> str:
        return EXTENSIONS[self.output_format]


def generate(args: Mapping[str, Any], call: ToolCall) -> dict[str, Any]:
    plugin = call.plugin
    key = (plugin.secret(KEY) or "").strip()
    if not key:
        raise ToolError(f"{KEY} is not set for this profile. Add your ElevenLabs API key to "
                        f"{_shown(plugin.home)}/.env (`hermes [-p <profile>] config set {KEY} <key>`) "
                        f"or in Settings → Plugins.")
    if not (key.isascii() and key.isprintable()):
        raise ToolError(f"{KEY} contains characters an API key cannot have; re-enter the key.")
    try:
        request = _request(args, plugin.settings)
    except ValueError as exc:
        raise ToolError(str(exc)) from None
    where = _shown_url(request.base_url)
    try:
        status, audio, reason, headers = _download(request, key)
    except Refused as exc:
        raise ToolError(f"ElevenLabs ({where}): {exc}. {NO_RETRY}") from None
    except httpx.TimeoutException as exc:
        raise ToolError(f"ElevenLabs ({where}) did not answer within {READ_TIMEOUT:g} seconds "
                        f"({type(exc).__name__}). {NO_RETRY}") from None
    except (httpx.HTTPError, httpx.InvalidURL) as exc:  # the text can quote request headers: name the class only
        raise ToolError(f"Could not reach ElevenLabs ({where}): {type(exc).__name__}. {NO_RETRY}") from None
    if status != 200:
        raise ToolError(_api_error(status, audio, reason))
    if not audio:
        raise ToolError("ElevenLabs returned an empty audio response")
    if not _is_audio(audio, request.extension):
        content_type = headers.get("content-type", "missing Content-Type").split(";", 1)[0]
        raise ToolError(f"ElevenLabs returned HTTP 200 with {content_type}, but the response is not "
                        f"recognizable {request.extension} audio")
    return _deliver(plugin, call.session_id, request, audio, headers)


def _deliver(plugin: Plugin, session_id: str, request: Request, audio: bytes,
             headers: Mapping[str, str]) -> dict[str, Any]:
    body = request.body
    sound_id = uuid.uuid4().hex[:12]
    folder = plugin.home / "cache" / "generated" / "audio"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = folder / f"sfx_{_slug(body['text'])}_{stamp}_{sound_id}.{request.extension}"
    path.write_bytes(audio)
    requested = body.get("duration_seconds")
    length = audio_length.seconds(audio, request.extension)
    result: dict[str, Any] = {
        "success": True, "file_path": str(path), "media_tag": f"MEDIA:{path}", "sound_id": sound_id,
        "model": body["model_id"], "output_format": request.output_format, "loop": body["loop"],
        "length_seconds": length, "requested_duration_seconds": requested, "bytes": len(audio),
    }
    if length is not None and requested is not None and abs(length - requested) >= 0.05:
        result["length_note"] = (f"ElevenLabs returned {length:g} s for the {requested:g} s requested; the file "
                                 f"is {length:g} s long (billing follows the request).")
    if cost := headers.get("character-cost"):
        result["billed_characters"] = cost
    library.record(plugin, {
        "id": sound_id, "prompt": body["text"], "duration_seconds": requested, "length_seconds": length,
        "loop": body["loop"], "prompt_influence": body.get("prompt_influence"), "model": body["model_id"],
        "output_format": request.output_format, "file_name": path.name, "bytes": len(audio),
        "billed_characters": result.get("billed_characters"), "session_id": session_id or None,
    })
    return result


# ── The request, checked before anything is billed ───────────────────────────


def _request(args: Mapping[str, Any], settings: Mapping[str, Any]) -> Request:
    """Raises ValueError with text the model can act on."""
    base_url = _base_url(settings.get("api_base_url"))
    model = settings.get("sound_model") or MODELS[0]
    if args.get("model") not in (None, ""):
        if args["model"] not in MODELS:
            raise ValueError(f"model must be one of {', '.join(MODELS)} (got {args['model']!r})")
        model = args["model"]
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        raise ValueError("prompt is required: describe the sound effect to generate")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"prompt is {len(prompt)} characters long; shorten it to at most {MAX_PROMPT_CHARS} "
                         f"characters")
    body: dict[str, Any] = {"text": prompt, "loop": _boolean(args.get("loop"), "loop"), "model_id": model}
    duration = _number(args.get("duration_seconds"), "duration_seconds", MIN_SECONDS, MAX_SECONDS)
    if duration is not None:
        body["duration_seconds"] = duration
    elif named := LENGTH_IN_PROMPT.search(prompt):
        raise ValueError(
            f"the prompt names a length ({named.group(0)!r}) but duration_seconds is not set: ElevenLabs "
            f"ignores lengths written in the prompt and bills an unset length at a higher flat rate. "
            f"Pass duration_seconds ({MIN_SECONDS:g}-{MAX_SECONDS:g}) for the clip's total length; drop that "
            f"length from the prompt, but keep timing that describes the sound itself (e.g. 'a beep every 2 "
            f"seconds').")
    influence = _number(args.get("prompt_influence"), "prompt_influence", 0.0, 1.0)
    if influence is not None:
        body["prompt_influence"] = influence
    return Request(base_url, settings.get("output_format") or "mp3_44100_128", body)


def _base_url(raw: object) -> str:
    """https, or http to this machine only: plain http elsewhere would send the key in cleartext."""
    text = str(raw or DEFAULT_BASE_URL).strip().rstrip("/")
    parts: SplitResult | None = urlsplit(text)
    try:
        _ = parts.port  # a non-numeric or out-of-range port raises
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError(f"{SETTINGS}.api_base_url must be an https URL")
    if parts.scheme == "http" and not _loopback(parts.hostname):
        raise ValueError(f"{SETTINGS}.api_base_url must use https (http is allowed only for localhost)")
    return text


def _loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _number(raw: object, key: str, low: float, high: float) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        if isinstance(raw, bool):
            raise TypeError
        value = float(raw)  # type: ignore[arg-type]  # anything float() refuses is the caller's error
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} must be a number between {low:g} and {high:g}") from None
    if not (math.isfinite(value) and low <= value <= high):
        raise ValueError(f"{key} must be between {low:g} and {high:g} (got {raw!r})")
    return value


def _boolean(raw: object, key: str) -> bool:
    if raw is None or isinstance(raw, bool):
        return bool(raw)
    word = raw.strip().lower() if isinstance(raw, str) else None
    if word in ("true", "1", "yes", "on"):
        return True
    if word in ("false", "0", "no", "off", ""):
        return False
    raise ValueError(f"{key} must be true or false (got {raw!r})")


# ── The call ─────────────────────────────────────────────────────────────────


def _download(request: Request, key: str) -> tuple[int, bytes, str, httpx.Headers]:
    """The response under an overall deadline that covers the wait for headers as well. The request runs on
    a daemon thread: closing a client does not interrupt a blocked socket read on every OS, so the deadline
    cannot rest on that. A thread left behind ends at its own read timeout."""
    client = httpx.Client(timeout=READ_TIMEOUT)
    outcome: list[tuple[int, bytes, str, httpx.Headers] | BaseException] = []

    def work() -> None:
        try:
            outcome.append(_fetch(client, request, key))
        except Exception as exc:  # noqa: BLE001 -- raised again on the caller's thread below
            outcome.append(exc)

    worker = threading.Thread(target=work, name="elevenlabs-sfx-download", daemon=True)
    worker.start()
    worker.join(DEADLINE)
    client.close()
    if not outcome:
        raise Refused(f"no complete response within {DEADLINE:g} seconds")
    if isinstance(result := outcome[0], BaseException):
        raise result
    return result


def _fetch(client: httpx.Client, request: Request, key: str) -> tuple[int, bytes, str, httpx.Headers]:
    with client.stream("POST", f"{request.base_url}/v1/sound-generation",
                       params={"output_format": request.output_format}, json=request.body,
                       headers={"xi-api-key": key, "accept": "audio/*"}) as response:
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_AUDIO_BYTES:
            raise Refused(f"response of {declared} bytes is over the {MAX_AUDIO_BYTES} byte cap")
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > MAX_AUDIO_BYTES:
                raise Refused(f"response is over the {MAX_AUDIO_BYTES} byte cap")
            chunks.append(chunk)
        return response.status_code, b"".join(chunks), response.reason_phrase, response.headers


def _api_error(status: int, body: bytes, reason: str) -> str:
    """ElevenLabs errors are `{"detail": {"status", "message"}}` or FastAPI's `{"detail": [{"loc", "msg"}]}`;
    anything else is quoted raw (500 characters)."""
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    detail = payload.get("detail") if isinstance(payload, dict) else None
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("status") or str(detail)
    elif isinstance(detail, list):
        message = "; ".join(
            f"{'.'.join(str(p) for p in item.get('loc', [])[1:]) or 'request'}: {item.get('msg')}"
            for item in detail if isinstance(item, dict)) or str(detail)
    else:
        message = body.decode("utf-8", "replace").strip()[:500] or reason
    hint = DETAIL_HINTS.get(detail.get("status") if isinstance(detail, dict) else None) or STATUS_HINTS.get(status, "")
    return f"ElevenLabs returned HTTP {status}: {message}{hint}"


def _is_audio(audio: bytes, extension: str) -> bool:
    """The container asked for, recognized by its first bytes (ElevenLabs' Content-Type is not trusted)."""
    if extension == "wav":
        return audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"
    if extension == "opus":
        return audio.startswith(b"OggS") and b"OpusHead" in audio[:512]
    return audio.startswith(b"ID3") or (len(audio) >= 2 and audio[0] == 0xFF and audio[1] & 0xE0 == 0xE0)


# ── Names shown to people ────────────────────────────────────────────────────


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "sound"


def _shown(home: Path) -> str:
    """The profile folder as people write it (`~/.hermes`)."""
    try:
        return "~/" + home.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(home)


def _shown_url(url: str) -> str:
    """*url* without user info, for error text."""
    parts = urlsplit(url)
    host = f"[{parts.hostname}]" if ":" in (parts.hostname or "") else parts.hostname or ""
    return urlunsplit(parts._replace(netloc=f"{host}:{parts.port}" if parts.port else host))
