"""Wire ownership and cleanup for live dictation. The microphone also records a fallback upload."""

import base64
import binascii
import secrets
import threading
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from hermes.rpc import voice_types as vt
from hermes.rpc.server import Call, Fail

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.rpc.assembly import Services
    from hermes.tools.media.stt import HomeSpeech, Transcript
    from hermes.tools.media.stt.streaming import Stream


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
    from hermes.core.scalars import parse_int
    from hermes.tools.media.stt import Settings, provider, transcribe
    from hermes.tools.media.stt.cache import LocalModels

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
        return transcribe(path, context)
    timeout = parse_int(settings.own("local").get("unload_after_idle_seconds"), 0, lo=0)
    with models.borrow(timeout) as held:
        return transcribe(path, context, models=held)


def filter_text(context: HomeSpeech, text: str, echo: str | None) -> str:
    """Both streaming and upload ignore a speaker's echo or silence hallucination."""
    from hermes.tools.media.stt import hallucination, is_reply_echo
    from hermes.tools.media.tts import section, spoken_text

    text = text.strip()
    if echo and is_reply_echo(text, spoken_text(echo)):
        return ""
    if hallucination(text):
        stops = section(context.config.data, "voice").get("stop_phrases", ["stop"])
        phrases = stops if isinstance(stops, (list, tuple)) else [stops]
        if text.rstrip(".!").lower() not in {"bye", *(str(p).strip().lower() for p in phrases)}:
            return ""
    return text


def control(call: Call[Services], params: vt.DictationControl) -> vt.DictationResult:
    from hermes.rpc.handlers.capabilities import _speech
    from hermes.tools.media.stt import Settings
    from hermes.tools.media.stt.streaming import Stream, plan

    connection = call.connection
    if params.action in {"status", "start"}:
        context = _speech(call.services.home)
        target = plan(Settings.of(context), opening=params.action == "start")
        if target is None:
            return vt.DictationResult()
        status = vt.DictationResult(provider=target.provider, sample_rate=target.sample_rate,
                                    frame_length=target.sample_rate // 10)
        if params.action == "status":
            return status
        if connection.closed or connection.recording is not None:
            raise Fail("conflict", "This connection cannot start another recording.")
        try:
            stream = Stream(target)
        except Exception:
            raise Fail("unsupported", "Could not open a live transcription stream.") from None
        status = replace(status, token=secrets.token_urlsafe())
        with connection.lock:
            if connection.closed or connection.recording is not None:
                stream.close()
                raise Fail("conflict", "This connection cannot start another recording.")
            connection.recording = Recording(status, stream, context)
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
            return replace(status, transcript=recording.stream.feed(pcm))
        release = True
        text = filter_text(recording.context, recording.stream.finish(), params.echo_of)
        return replace(status, token="", final=True, transcript=text)
    except Fail:
        raise
    except Exception:
        release = True
        raise Fail("internal", "Live transcription interrupted.") from None
    finally:
        if release:
            with connection.lock:
                if connection.recording is recording:
                    connection.recording = None
            recording.close()
        recording.operation.release()
