"""The three live-transcription websocket protocols: what goes out for audio and for the end of speech,
and what each server event means, as typed values.

A wire is used from two threads of one `LiveTranscription`: the writer calls `opening`, `audio` and
`ending`; the reader calls `heard`. Each method touches only its own side's state.
"""

import base64
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit, urlunsplit

from hermes.tools.media.stt.resample import Resampler

RATE = 16000                          # the PCM every wire is fed: 16 kHz mono s16le
OPENAI_RATE = 24000                   # the Realtime endpoint refuses less
OPENAI_LIVE_MODEL = "gpt-live-transcribe"   # the one model that sends deltas before the commit
ELEVENLABS_LIVE_MODEL = "scribe_v2_realtime"

Frame = str | bytes


@dataclass(frozen=True, slots=True)
class Opened:
    """The server accepts audio from now on."""


@dataclass(frozen=True, slots=True)
class Partial:
    text: str


@dataclass(frozen=True, slots=True)
class Final:
    text: str


@dataclass(frozen=True, slots=True)
class Failed:
    message: str


Heard = Opened | Partial | Final | Failed


class Wire(Protocol):
    @property
    def provider(self) -> str: ...
    @property
    def url(self) -> str: ...
    @property
    def headers(self) -> Mapping[str, str]: ...
    @property
    def waits_for_open(self) -> bool:
        """Audio before `Opened` is held, and dropped if speech ends first."""
        ...

    def opening(self) -> list[Frame]: ...
    def audio(self, pcm: bytes) -> list[Frame]: ...
    def ending(self) -> list[Frame] | Final: ...
    def heard(self, event: Mapping[str, Any], ending: bool) -> list[Heard]: ...


def event_of(raw: Frame) -> Mapping[str, Any] | None:
    """A server text frame as a JSON object; binary frames and anything else are not events."""
    if isinstance(raw, bytes):
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def socket_url(base: str, path: str, query: Mapping[str, str | int]) -> str:
    """`base` (an http(s) API root) as the ws(s) URL of `path` under it."""
    parts = urlsplit(base.rstrip("/"))
    scheme = "wss" if parts.scheme == "https" else "ws"
    return urlunsplit((scheme, parts.netloc, f"{parts.path}/{path}", urlencode(query), ""))


def _text(event: Mapping[str, Any], key: str) -> str:
    value = event.get(key)
    return value.strip() if isinstance(value, str) else ""


def _joined(*parts: str) -> str:
    return " ".join(p for p in parts if p).strip()


@dataclass(slots=True)
class OpenAIWire:
    """A Realtime `type: transcription` session; turn detection off, one commit at the end."""

    key: str = field(repr=False)
    base: str
    model: str
    language: str | None
    prompt: str | None
    provider: str = "openai"
    waits_for_open: bool = False
    _up: Resampler = field(default_factory=lambda: Resampler(RATE, OPENAI_RATE))
    _sent: bool = False
    _text: str = ""

    @property
    def url(self) -> str:
        return socket_url(self.base, "realtime", {"intent": "transcription"})

    @property
    def headers(self) -> Mapping[str, str]:
        return {"Authorization": f"Bearer {self.key}"}

    def opening(self) -> list[Frame]:
        transcription: dict[str, Any] = {"model": self.model}
        if self.language:   # gpt-live-transcribe takes a list and refuses the singular field
            transcription["languages" if self.model == OPENAI_LIVE_MODEL else "language"] = (
                [self.language] if self.model == OPENAI_LIVE_MODEL else self.language)
        if self.prompt:
            transcription["prompt"] = self.prompt
        audio = {"format": {"type": "audio/pcm", "rate": OPENAI_RATE}, "transcription": transcription,
                 "turn_detection": None}
        return [json.dumps({"type": "session.update", "session": {"type": "transcription",
                                                                   "audio": {"input": audio}}})]

    def audio(self, pcm: bytes) -> list[Frame]:
        if not (up := self._up(pcm)):
            return []
        self._sent = True
        return [json.dumps({"type": "input_audio_buffer.append", "audio": base64.b64encode(up).decode()})]

    def ending(self) -> list[Frame] | Final:
        return [json.dumps({"type": "input_audio_buffer.commit"})] if self._sent else Final("")

    def heard(self, event: Mapping[str, Any], ending: bool) -> list[Heard]:
        kind = str(event.get("type") or "")
        if kind.endswith("input_audio_transcription.delta"):
            delta = event.get("delta")
            self._text += delta if isinstance(delta, str) else ""
            return [Partial(self._text)]
        if kind.endswith("input_audio_transcription.completed"):
            return [Final(_text(event, "transcript") or self._text.strip())]
        if kind == "error":
            error = event.get("error")
            message = str((error.get("message") if isinstance(error, dict) else None) or "provider error")
            # A commit of under 100 ms of audio is "buffer too small": the user said nothing.
            return [Final("") if "buffer too small" in message.lower() else Failed(message)]
        return []


@dataclass(slots=True)
class XAIWire:
    """`/v1/stt` with interim results: raw PCM frames out, `audio.done` at the end."""

    key: str = field(repr=False)
    base: str
    model: str
    language: str | None
    provider: str = "xai"
    waits_for_open: bool = True       # the server drops audio sent before `transcript.created`
    _said: list[str] = field(default_factory=list)      # closed utterances
    _pieces: list[str] = field(default_factory=list)    # final pieces of the open utterance
    _interim: str = ""

    @property
    def url(self) -> str:
        query: dict[str, str | int] = {"sample_rate": RATE, "encoding": "pcm", "interim_results": "true",
                                       "model": self.model}
        if self.language:
            query["language"] = self.language
        return socket_url(self.base, "stt", query)

    @property
    def headers(self) -> Mapping[str, str]:
        return {"Authorization": f"Bearer {self.key}"}

    def opening(self) -> list[Frame]:
        return []

    def audio(self, pcm: bytes) -> list[Frame]:
        return [pcm]

    def ending(self) -> list[Frame] | Final:
        return [json.dumps({"type": "audio.done"})]

    def _so_far(self) -> str:
        return _joined(*self._said, *self._pieces, self._interim)

    def heard(self, event: Mapping[str, Any], ending: bool) -> list[Heard]:
        match event.get("type"):
            case "transcript.created":
                return [Opened()]
            case "transcript.partial":
                text = _text(event, "text")
                if event.get("speech_final"):
                    self._said.append(text)
                    self._pieces, self._interim = [], ""
                elif event.get("is_final"):
                    self._pieces.append(text)
                    self._interim = ""
                else:
                    self._interim = text
                return [Partial(self._so_far())]
            case "transcript.done":
                return [Final(self._so_far())]
            case "error":
                return [Failed(str(event.get("message") or "provider error"))]
        return []


_ELEVENLABS_QUIET = frozenset({"session_started", "committed_transcript_with_timestamps", "warning"})


@dataclass(slots=True)
class ElevenLabsWire:
    """Scribe v2 realtime: base64 chunks in JSON, server VAD commits, one forced commit at the end."""

    key: str = field(repr=False)
    base: str
    language: str | None
    provider: str = "elevenlabs"
    waits_for_open: bool = False
    _committed: list[str] = field(default_factory=list)
    _interim: str = ""

    @property
    def url(self) -> str:
        query: dict[str, str | int] = {"model_id": ELEVENLABS_LIVE_MODEL, "audio_format": f"pcm_{RATE}",
                                       "commit_strategy": "vad"}
        if self.language:
            query["language_code"] = self.language
        return socket_url(self.base, "speech-to-text/realtime", query)

    @property
    def headers(self) -> Mapping[str, str]:
        return {"xi-api-key": self.key}

    @staticmethod
    def _chunk(pcm: bytes, commit: bool) -> str:
        return json.dumps({"message_type": "input_audio_chunk", "audio_base_64": base64.b64encode(pcm).decode(),
                           "commit": commit, "sample_rate": RATE})

    def opening(self) -> list[Frame]:
        return []

    def audio(self, pcm: bytes) -> list[Frame]:
        return [self._chunk(pcm, False)]

    def ending(self) -> list[Frame] | Final:
        return [self._chunk(b"", True)]

    def heard(self, event: Mapping[str, Any], ending: bool) -> list[Heard]:
        kind = event.get("message_type")
        if kind == "partial_transcript":
            self._interim = _text(event, "text")
            return [Partial(_joined(*self._committed, self._interim))]
        if kind == "committed_transcript":
            if text := _text(event, "text"):
                self._committed.append(text)
            self._interim = ""
            so_far = _joined(*self._committed)
            return [Partial(so_far), Final(so_far)] if ending else [Partial(so_far)]
        if kind in ("insufficient_audio_activity", "commit_throttled"):
            return [Final(_joined(*self._committed, self._interim))] if ending else []
        if isinstance(kind, str) and kind and kind not in _ELEVENLABS_QUIET and "error" in event:
            return [Failed(f"{kind}: {event['error']}")]
        return []
