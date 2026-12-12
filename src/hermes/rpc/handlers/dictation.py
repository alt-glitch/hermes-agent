"""Wire ownership and cleanup for live dictation. The microphone also records a fallback upload."""

import base64
import binascii
import secrets
import threading
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from hermes.core.scalars import parse_int
from hermes.core.units import seconds
from hermes.rpc import voice_types as vt
from hermes.rpc.handlers import voice
from hermes.rpc.server import Call, Fail
from hermes.tools.media.stt import Settings, hallucination, is_reply_echo, provider, transcribe
from hermes.tools.media.stt.cache import LocalModels
from hermes.tools.media.stt.streaming import Stream, plan
from hermes.tools.media.tts import section, spoken_text

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.rpc.assembly import Services
    from hermes.tools.media.stt import HomeSpeech, Transcript


@dataclass(frozen=True, slots=True)
class Recording:
    status: vt.DictationResult
    stream: Stream
    context: HomeSpeech
    operation: threading.Lock = field(default_factory=threading.Lock)

    def close(self) -> None:
        self.stream.close()


def upload(call: Call[Services], path: Path, context: HomeSpeech) -> Transcript:
    """Keep a local decoder for subsequent takes until idle, provider change or disconnect."""
    settings = Settings.of(context)
    local = provider(settings) == "local"
    connection = call.connection
    with connection.lock:
        if connection.closed:
            raise Fail("conflict", "Voice connection closed")
        previous = connection.local_models
        models = (previous or LocalModels()) if local else None
        connection.local_models = models
    if models is None:
        if previous is not None:
            previous.close()
        voice.check_owner(call)
        return transcribe(path, context)
    timeout = parse_int(settings.own("local").get("unload_after_idle_seconds"), 0, lo=0)
    with models.borrow(seconds(timeout)) as held:
        voice.check_owner(call)
        if connection.local_models is not models:
            raise Fail("conflict", "The selected voice model changed.")
        return transcribe(path, context, models=held)


def filter_text(context: HomeSpeech, text: str, echo: str | None) -> str:
    """Both streaming and upload ignore a speaker's echo or silence hallucination."""
    text = text.strip()
    if echo and is_reply_echo(text, spoken_text(echo)):
        return ""
    if hallucination(text):
        stops = section(context.config.data, "voice").get("stop_phrases", ["stop"])
        phrases = stops if isinstance(stops, (list, tuple)) else [stops]
        if text.rstrip(".!").lower() not in {"bye", *(str(p).strip().lower() for p in phrases)}:
            return ""
    return text


def _check(call: Call[Services]) -> None:
    connection = call.connection
    try:
        voice.check_owner(call)
    except Fail:
        with connection.lock:
            stale, connection.recording = connection.recording, None
        if stale is not None:
            stale.close()
        raise


def control(call: Call[Services], params: vt.DictationControl) -> vt.DictationResult:
    connection = call.connection
    if params.action in {"status", "start"}:
        _check(call)
        if params.action == "start" and connection.recording is not None:
            raise Fail("conflict", "This connection cannot start another recording.")
        context = voice.context(call.services.home)
        target = plan(Settings.of(context), opening=params.action == "start")
        _check(call)
        if target is None:
            return vt.DictationResult()
        status = vt.DictationResult(provider=target.provider, sample_rate=target.sample_rate,
                                    frame_length=target.sample_rate // 10)
        if params.action == "status":
            return status
        try:
            stream = Stream(target, check_owner=lambda: voice.check_owner(call))
        except Fail:
            raise
        except Exception:
            raise Fail("unsupported", "Could not open a live transcription stream.") from None
        status = replace(status, token=secrets.token_urlsafe())
        try:
            voice.check_owner(call)
            with connection.lock:
                if connection.closed or connection.recording is not None:
                    raise Fail("conflict", "This connection cannot start another recording.")
                connection.recording = Recording(status, stream, context)
        except Fail:
            stream.close()
            raise
        return status

    with connection.lock:
        recording = connection.recording
        if recording is None or recording.status.token != params.token:
            raise Fail("conflict", "This recording is no longer active.")
        if params.action == "cancel":
            connection.recording = None
    if params.action == "cancel":
        recording.close()
        return vt.DictationResult()
    if not recording.operation.acquire(blocking=False):
        raise Fail("busy", "Wait for the previous transcription frame.")
    status = recording.status
    release = False
    try:
        voice.check_owner(call)
        if connection.recording is not recording:
            raise Fail("conflict", "This recording is no longer active.")
        if params.action == "feed":
            try:
                if not params.pcm or len(params.pcm) > status.frame_length * 4:
                    raise ValueError
                pcm = base64.b64decode(params.pcm, validate=True)
                if len(pcm) % 2 or len(pcm) > status.frame_length * 2:
                    raise ValueError
            except (binascii.Error, ValueError):
                raise Fail("invalid_params", "Expected mono signed 16-bit PCM.", path="$.pcm") from None
            status = replace(status, transcript=recording.stream.feed(pcm))
        else:
            release = True
            text = filter_text(recording.context, recording.stream.finish(), params.echo_of)
            status = replace(status, token="", final=True, transcript=text)
        voice.check_owner(call)
        if connection.recording is not recording:
            raise Fail("conflict", "This recording is no longer active.")
        return status
    except Fail as error:
        release = error.kind == "conflict"
        raise
    except Exception:
        release = True
        raise Fail("internal", "Live transcription interrupted.") from None
    finally:
        if release:
            with connection.lock:
                stopped_here = connection.recording is recording
                if stopped_here:
                    connection.recording = None
            if stopped_here:
                recording.close()
        recording.operation.release()
