"""One ElevenLabs request: settings, key, deadline, byte cap and readable errors.

Every tool goes through `call()`: one request to `{api_base_url}{path}` with the `xi-api-key` header, the answer
streamed under a byte cap and an overall deadline (on a worker: closing a client does not interrupt a blocked socket
read on every OS), ElevenLabs' error bodies turned into a sentence the model can act on. Exception text from httpx
can echo request headers, so only the exception class is ever reported.
"""

import email.parser
import email.policy
import ipaddress
import json
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx
from hermes_plugin import JsonValue, Plugin

from .jobs import NO_RETRY, Failure

API_KEY_ENV = "ELEVENLABS_API_KEY"
SETTINGS_KEY = "plugins.entries.elevenlabs-music.settings"
MODELS = ("music_v1", "music_v2", "music_v2_5")
PLAN_MODELS = ("music_v2", "music_v2_5")   # models that take a chunk composition plan
FORMATS = {"mp3_44100_128": "mp3", "mp3_44100_192": "mp3", "mp3_48000_192": "mp3", "mp3_48000_320": "mp3",
           "opus_48000_128": "opus", "opus_48000_192": "opus"}
LEGACY_FORMATS = {"mp3_44100_128", "mp3_44100_192", "opus_48000_128", "opus_48000_192"}  # stems, video
CONNECT_READ_TIMEOUT = 120.0
MAX_RESPONSE_BYTES = 200 * 1024 * 1024
KEYS_URL = "https://elevenlabs.io/app/settings/api-keys"


class ResponseRefused(Exception):
    """The endpoint answered, but with a body over the size cap."""


@dataclass(frozen=True, slots=True)
class Settings:
    model: str
    output_format: str
    base_url: str
    store_for_editing: bool
    chat_app_wait_seconds: float


def _loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def read_settings(plugin: Plugin) -> Settings:
    """Every setting, checked: a hand-edited config.yaml must not make ElevenLabs bill for audio that is then saved
    under the wrong extension or refused. Choices and types are the manifest's (strict); the ranges are here."""
    settings = plugin.settings
    model, output_format = str(settings["music_model"]), str(settings["output_format"])
    base_url = str(settings["api_base_url"] or "https://api.elevenlabs.io").strip().rstrip("/")
    store = bool(settings["store_for_editing"])
    wait = settings["chat_app_wait_seconds"]
    if not isinstance(wait, int) or not 0 <= wait <= 240:
        raise ValueError(f"{SETTINGS_KEY}.chat_app_wait_seconds must be a number from 0 to 240")
    parts = urlsplit(base_url)
    try:
        _ = parts.port  # raises on a non-numeric or out-of-range port
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError(f"{SETTINGS_KEY}.api_base_url must be an https URL")
    if parts.scheme == "http" and not _loopback(parts.hostname):
        # Plain http would send the xi-api-key header in cleartext; only a local stand-in may use it.
        raise ValueError(f"{SETTINGS_KEY}.api_base_url must use https (http is allowed only for localhost)")
    return Settings(model, output_format, base_url, store, float(wait))


def display_url(url: str) -> str:
    parts = urlsplit(url)
    host = f"[{parts.hostname}]" if ":" in (parts.hostname or "") else parts.hostname or ""
    return urlunsplit(parts._replace(netloc=f"{host}:{parts.port}" if parts.port else host))


def shown_home(home: Path) -> str:
    """The profile folder as people write it (`~/.hermes`, main's `display_hermes_home`)."""
    try:
        return "~/" + home.relative_to(Path.home()).as_posix()
    except ValueError:
        return str(home)


def api_key(plugin: Plugin) -> str:
    """The profile's key, or `Failure` saying how to set it."""
    key = (plugin.secret(API_KEY_ENV) or "").strip()
    if not key:
        raise Failure(f"{API_KEY_ENV} is not set for this profile. Add your ElevenLabs API key to "
                      f"{shown_home(plugin.home)}/.env (`hermes [-p <profile>] config set {API_KEY_ENV} <key>`) "
                      f"or in Settings → Plugins.")
    if not (key.isascii() and key.isprintable()):
        raise Failure(f"{API_KEY_ENV} contains characters an API key cannot have; re-enter the key.")
    return key


def available(plugin: Plugin) -> bool:
    return bool((plugin.secret(API_KEY_ENV) or "").strip())


_ERROR_HINTS = {
    "invalid_api_key": f" (ELEVENLABS_API_KEY is not a valid ElevenLabs key; create one at {KEYS_URL})",
    "missing_permissions": f" (enable Music access for this API key at {KEYS_URL})",
    "quota_exceeded": " (the ElevenLabs account is out of credits)",
}
_STATUS_HINTS = {401: " (check ELEVENLABS_API_KEY and your plan's remaining credits)",
                 402: " (the Music API needs a paid ElevenLabs plan)",
                 403: " (the Music API needs a paid ElevenLabs plan, or this feature needs a higher tier)",
                 429: " (rate limited or out of credits; try again later)"}


def api_error(status: int, body: bytes, reason: str) -> str:
    """ElevenLabs errors come as `{"detail": {"status", "message"}}` or FastAPI's `{"detail": [{"loc", "msg"}]}`."""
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
    elif isinstance(detail, str):
        message = detail
    else:
        message = body.decode("utf-8", "replace").strip()[:500] or reason
    vendor = str(detail.get("status") or "") if isinstance(detail, dict) else ""
    hint = _ERROR_HINTS.get(vendor) or _STATUS_HINTS.get(status, "")
    return f"ElevenLabs returned HTTP {status}: {message}{hint}"


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    body: bytes
    reason: str
    headers: Mapping[str, str]

    def json(self) -> JsonValue:
        return json.loads(self.body)


@dataclass(frozen=True, slots=True)
class Request:
    """One request's parts (httpx's own parameter names)."""

    params: Mapping[str, str] | None = None
    json: JsonValue = None
    data: Mapping[str, str] | None = None
    files: list[tuple[str, tuple[str, bytes, str]]] | None = None


def _fetch(client: httpx.Client, method: str, url: str, key: str, request: Request, cap: int) -> Response:
    with client.stream(method, url, headers={"xi-api-key": key}, params=request.params, json=request.json,
                       data=request.data, files=request.files) as response:
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > cap:
            raise ResponseRefused(f"response of {declared} bytes is over the {cap} byte cap")
        chunks, size = [], 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > cap:
                raise ResponseRefused(f"response is over the {cap} byte cap")
            chunks.append(chunk)
        return Response(response.status_code, b"".join(chunks), response.reason_phrase,
                        {k.lower(): v for k, v in response.headers.items()})


def call(plugin: Plugin, settings: Settings, method: str, path: str, *, deadline: float,
         request: Request = Request(), cap: int = MAX_RESPONSE_BYTES) -> Response:
    """One request under *deadline* seconds, the wait for headers included. Raises `Failure` for anything but an
    answer; a non-2xx answer is returned for `ok` to map. The request runs on a daemon thread: closing a client does
    not interrupt a blocked socket read on every OS, so the deadline cannot rest on that; a thread left behind ends
    at its own read timeout."""
    key = api_key(plugin)
    client = httpx.Client(timeout=CONNECT_READ_TIMEOUT)
    outcome: list[Response | Exception] = []

    def work() -> None:
        try:
            outcome.append(_fetch(client, method, f"{settings.base_url}{path}", key, request, cap))
        except Exception as exc:  # raised again on the caller's thread below
            outcome.append(exc)

    worker = threading.Thread(target=work, name="elevenlabs-music-request", daemon=True)
    worker.start()
    worker.join(deadline)
    client.close()
    where = display_url(settings.base_url)
    if not outcome:
        raise Failure(f"ElevenLabs ({where}): no complete response within {deadline:g} seconds. {NO_RETRY}")
    result = outcome[0]
    if isinstance(result, ResponseRefused):
        raise Failure(f"ElevenLabs ({where}): {result}. {NO_RETRY}")
    if isinstance(result, httpx.TimeoutException):
        raise Failure(f"ElevenLabs ({where}) did not answer within {CONNECT_READ_TIMEOUT:g} seconds "
                      f"({type(result).__name__}). {NO_RETRY}")
    if isinstance(result, httpx.HTTPError | httpx.InvalidURL):  # the text can quote request headers: the class only
        raise Failure(f"Could not reach ElevenLabs ({where}): {type(result).__name__}. {NO_RETRY}")
    if isinstance(result, Exception):
        raise result
    return result


def ok(response: Response) -> Response:
    """*response* when it is a 2xx with a body, else `Failure` with ElevenLabs' message."""
    if not 200 <= response.status < 300:
        raise Failure(api_error(response.status, response.body, response.reason))
    if not response.body:
        raise Failure("ElevenLabs returned an empty response")
    return response


def split_multipart(response: Response) -> tuple[dict[str, JsonValue], bytes]:
    """`(metadata, audio)` from `/v1/music/detailed`'s multipart/mixed answer: a JSON part, then the audio part.
    Parsed by the standard library's MIME parser (bytes kept as sent)."""
    ctype = response.headers.get("content-type", "")
    if not ctype.lower().startswith("multipart/") or "boundary=" not in ctype.lower():
        raise Failure(f"ElevenLabs answered with {ctype or 'no content type'}, not the multipart reply this tool "
                      f"reads. {NO_RETRY}")
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        b"content-type: " + ctype.encode("latin-1") + b"\r\n\r\n" + response.body)
    metadata: dict[str, JsonValue] = {}
    audio = b""
    for part in message.iter_parts() if message.is_multipart() else ():
        payload = part.get_payload(decode=True)
        content = payload if isinstance(payload, bytes) else b""
        kind = part.get_content_type()
        if kind == "application/json":
            try:
                parsed = json.loads(content)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                metadata = parsed
        elif kind.startswith("audio/") or "attachment" in str(part.get("content-disposition", "")):
            audio = content
    if not audio:
        raise Failure(f"ElevenLabs' reply held no audio part. {NO_RETRY}")
    return metadata, audio
