"""Cloud transcription over HTTP: the OpenAI shape (OpenAI, the managed gateway, Groq, DeepInfra), Mistral
Voxtral, xAI and ElevenLabs Scribe.

The OpenAI and Mistral SDKs only wrap these multipart requests, so they are sent with `net.Http`; the
fields, path and auth header are the ones the SDK sends. Failures become `Transcript.failed` with `main`'s
wording.
"""

import re
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from hermes.core.scalars import parse_bool, parse_float, parse_int
from hermes.model import Cancel
from hermes.tools.media.stt.audio import transcode
from hermes.tools.media.stt.settings import GROQ_MODELS, OPENAI_MODELS, RETIRED_GROQ, Settings, Transcript, xai_model
from hermes.tools.media.tts import EndpointUnavailable, Tool
from hermes.tools.net import Http, HttpError, Part, Response, TooLarge, multipart

_ASR_PREFIX = re.compile(
    r"\s*language\s+[\w.-]+(?:\s*<audio_language>[^<]*</audio_language>)?\s*<asr_text>\s*(?P<text>.*)",
    re.IGNORECASE | re.DOTALL)
_RETRY = frozenset({408, 409, 429})


class NoText(ValueError):
    """The provider answered with a structured body that carries no transcript; the message is its own."""


@dataclass(frozen=True, slots=True)
class Job:
    """One file to one provider."""

    settings: Settings
    path: str
    model: str
    prompt: str | None
    cancel: Cancel
    ffmpeg: Tool | None

    def http(self, timeout: float) -> Http:
        return Http(self.settings.environ, cancel=self.cancel, timeout=timeout)

    def form(self, fields: dict[str, str], path: str | None = None) -> tuple[bytes, dict[str, str]]:
        audio = Path(path or self.path)
        body, kind = multipart(fields, [Part("file", audio.name, audio.read_bytes())])
        return body, {"Content-Type": kind}


def text_of(answer: Any) -> str:
    """The transcript in a text, dict or JSON answer. A structured answer without text raises `NoText`
    with its own error: its repr must never be returned as what the user said."""
    if isinstance(answer, str):
        text = answer.strip()
    elif isinstance(answer, dict):
        if not isinstance(answer.get("text"), str):
            raise NoText(str(answer["error"]) if answer.get("error") else "Transcription response contained no text")
        text = answer["text"].strip()
    else:
        text = str(answer).strip()
    found = _ASR_PREFIX.match(text)
    return found.group("text").strip() if found else text


def _sdk_error(error: HttpError) -> str:
    body = error.json()
    return f"API error: Error code: {error.status} - {body if body is not None else error.text()}"


def _send(job: Job, url: str, fields: dict[str, str], headers: dict[str, str], path: str | None = None) -> Response:
    """One OpenAI-shaped upload, retried `stt.openai.max_retries` times on a dropped connection, 408/409/429
    or 5xx (the SDK's policy), within `stt.openai.timeout` seconds each."""
    own = job.settings.own("openai")
    attempts = 1 + max(parse_int(own.get("max_retries"), 1), 0)
    http = job.http(parse_float(own.get("timeout"), 60.0))
    body, kind = job.form(fields, path)
    for attempt in range(attempts):
        try:
            return http.post(url, body=body, headers={**headers, **kind}, max_bytes=16 * 1024 * 1024)
        except HttpError as error:
            if attempt + 1 >= attempts or not (error.status in _RETRY or error.status >= 500):
                raise
        except (OSError, TooLarge):
            if attempt + 1 >= attempts:
                raise
        job.cancel.check()
        time.sleep(min(8.0, 0.5 * 2 ** attempt))
    raise AssertionError("unreachable")


def openai_shaped(job: Job, base: str, key: str, label: str, language: str | None) -> Transcript:
    """`POST {base}/audio/transcriptions`. A container the endpoint refuses (400 naming the file, or a bare
    5xx some compatible servers answer) is transcoded to m4a and sent once more."""
    model = job.model
    fields = {"model": model, "response_format": "text" if model == "whisper-1" or label == "groq" else "json"}
    if language and model == "gpt-transcribe" and label != "groq":
        fields["languages[]"] = language   # gpt-transcribe takes a list and refuses the old field
    elif language:
        fields["language"] = language
    if job.prompt:
        fields["prompt"] = job.prompt
    url, headers = f"{base}/audio/transcriptions", {"Authorization": f"Bearer {key}"}
    try:
        with tempfile.TemporaryDirectory(prefix="hermes-stt-") as work:
            try:
                response = _send(job, url, fields, headers)
            except HttpError as error:
                server = error.status >= 500
                if not server and not any(w in error.text().lower() for w in ("unsupported", "corrupted",
                                                                               "invalid file")):
                    raise
                converted, problem = transcode(job.path, work, job.ffmpeg)
                if problem or converted is None:
                    if server:
                        raise
                    return Transcript.failed(problem or "transcode failed")
                response = _send(job, url, fields, headers, converted)
        answer = response.text() if fields["response_format"] == "text" else response.json()
        return Transcript.ok(text_of(answer), label)
    except NoText as error:
        return Transcript.failed(str(error))
    except HttpError as error:
        return Transcript.failed(_sdk_error(error))
    except TimeoutError:
        return Transcript.failed("Connection error: Request timed out.")
    except OSError:
        return Transcript.failed("Connection error: Connection error.")
    except Exception as error:
        return Transcript.failed(f"Transcription failed: {error}")


def groq(job: Job) -> Transcript:
    key = job.settings.key("GROQ_API_KEY")
    if not key:
        return Transcript.failed("GROQ_API_KEY not set")
    if job.model in OPENAI_MODELS | RETIRED_GROQ:   # OpenAI-only or shut down
        job = _with_model(job, job.settings.key("STT_GROQ_MODEL") or "whisper-large-v3-turbo")
    base = (job.settings.key("GROQ_BASE_URL") or "https://api.groq.com/openai/v1").rstrip("/")
    return openai_shaped(job, base, key, "groq", job.settings.language("groq"))


def openai(job: Job) -> Transcript:
    try:
        endpoint = job.settings.openai_endpoint()
    except EndpointUnavailable as error:
        return Transcript.failed(str(error))
    if job.model in GROQ_MODELS | RETIRED_GROQ:
        job = _with_model(job, job.settings.key("STT_OPENAI_MODEL") or "whisper-1")
    return openai_shaped(job, endpoint.base_url, endpoint.api_key, "openai", job.settings.language("openai"))


def deepinfra(job: Job) -> Transcript:
    from hermes.tools.media.tts.vendors import deepinfra_models

    key = job.settings.key("DEEPINFRA_API_KEY")
    if not key:
        return Transcript.failed("DEEPINFRA_API_KEY not set")
    model = job.model or next(iter(deepinfra_models(job.settings.environ, job.cancel, "stt", key)), "")
    if not model:
        return Transcript.failed("No DeepInfra STT model available. Pin one in config.yaml under stt.deepinfra.model, "
                                 "or check connectivity to api.deepinfra.com so the live catalog can be fetched.")
    own = job.settings.own("deepinfra")
    base = str(own.get("base_url") or job.settings.key("DEEPINFRA_BASE_URL") or
               "https://api.deepinfra.com/v1/openai").strip().rstrip("/")
    return openai_shaped(_with_model(job, model), base, key, "deepinfra", job.settings.language("deepinfra"))


def _with_model(job: Job, model: str) -> Job:
    return Job(job.settings, job.path, model, job.prompt, job.cancel, job.ffmpeg)


def mistral(job: Job) -> Transcript:
    """`POST /v1/audio/transcriptions` on Mistral (the SDK's request); `stt.mistral.base_url` may point
    elsewhere."""
    key = job.settings.key("MISTRAL_API_KEY")
    if not key:
        return Transcript.failed("MISTRAL_API_KEY not set")
    base = str(job.settings.own("mistral").get("base_url") or "https://api.mistral.ai").rstrip("/")
    fields = {"model": job.model}
    if language := job.settings.language("mistral"):
        fields["language"] = language
    if job.prompt:
        fields["prompt"] = job.prompt
    try:
        body, kind = job.form(fields)
        response = job.http(120.0).post(f"{base}/v1/audio/transcriptions", body=body,
                                        headers={"Authorization": f"Bearer {key}", **kind})
        return Transcript.ok(text_of(response.json()), "mistral")
    except NoText as error:
        return Transcript.failed(str(error))
    except HttpError as error:
        return Transcript.failed(f"Mistral transcription failed: "
                                 f"{'HTTPValidationError' if error.status == 422 else 'SDKError'}")
    except Exception as error:
        return Transcript.failed(f"Mistral transcription failed: {type(error).__name__}")


def _rest(job: Job, url: str, headers: dict[str, str], fields: dict[str, str], label: str, provider: str,
          detail: Callable[[Any], str], retry_login: Callable[[], str] | None = None) -> Transcript:
    """The multipart REST flow: non-200 is `<label> API error (HTTP n): detail`, an empty transcript is
    `no_speech` (silence is not a failure)."""
    try:
        body, kind = job.form(fields)
        response = job.http(120.0).post(url, body=body, headers={**headers, **kind}, raise_for_status=False)
        if response.status in (401, 403) and retry_login is not None and (token := retry_login()):
            replaced = {**headers, **kind, "Authorization": f"Bearer {token}"}
            response = job.http(120.0).post(url, body=body, headers=replaced, raise_for_status=False)
        if response.status != 200:
            try:
                why = detail(response.json()) or response.text()[:300]
            except (ValueError, AttributeError, TypeError):
                why = response.text()[:300]
            return Transcript.failed(f"{label} API error (HTTP {response.status}): {why}")
        text = text_of(response.json())
        if not text:
            return Transcript.failed(f"{label} returned empty transcript", no_speech=True)
        return Transcript.ok(text, provider)
    except NoText as error:
        return Transcript.failed(str(error))
    except Exception as error:
        return Transcript.failed(f"{label} transcription failed: {error}")


def xai(job: Job) -> Transcript:
    from hermes.tools.media.tts.vendors import user_agent

    settings = job.settings
    access = settings.xai_endpoint()
    if access is None:
        return Transcript.failed("No xAI credentials found. Configure xAI OAuth in `hermes model` or set XAI_API_KEY")
    own = settings.own("xai")
    language = settings.language("xai") or ""
    fields = {"model": xai_model(job.model, settings.environ)}
    if language:
        fields["language"] = language
    # `format` (spoken numbers as digits) requires `language`: without one the flag is dropped, not refused.
    flags = ((("format", True),) if language else ()) + (("diarize", False),)
    fields.update({flag: "true" for flag, default in flags if parse_bool(own.get(flag, default), default)})
    headers = {"Authorization": f"Bearer {access.token}", "User-Agent": user_agent("Hermes-Agent")}

    def error_message(body: Any) -> str:
        return body.get("error", {}).get("message", "") if isinstance(body, dict) else ""

    def retry() -> str:
        fresh = access.renew(rejected=True)
        return fresh if fresh != access.token else ""

    return _rest(job, f"{access.base_url}/stt", headers, fields, "xAI STT", "xai", error_message, retry)


def elevenlabs(job: Job) -> Transcript:
    settings = job.settings
    key = settings.key("ELEVENLABS_API_KEY")
    if not key:
        return Transcript.failed("ELEVENLABS_API_KEY not set")
    own = settings.own("elevenlabs")
    base = str(own.get("base_url") or settings.key("ELEVENLABS_STT_BASE_URL") or
               "https://api.elevenlabs.io/v1").strip().rstrip("/")
    fields = {"model_id": job.model,
              "tag_audio_events": str(parse_bool(own.get("tag_audio_events", False), False)).lower(),
              "diarize": str(parse_bool(own.get("diarize", False), False)).lower()}
    if language := settings.language("elevenlabs", "language_code"):
        fields["language_code"] = language

    def error_message(body: Any) -> str:
        value = body.get("detail") or body.get("error") if isinstance(body, dict) else None
        if isinstance(value, dict):
            return str(value.get("message") or value)
        return str(value) if value else ""
    return _rest(job, f"{base}/speech-to-text", {"xi-api-key": key}, fields, "ElevenLabs STT", "elevenlabs",
                 error_message)


CLOUD: Mapping[str, Callable[[Job], Transcript]] = MappingProxyType({
    "groq": groq, "openai": openai, "deepinfra": deepinfra, "mistral": mistral, "xai": xai, "elevenlabs": elevenlabs})
