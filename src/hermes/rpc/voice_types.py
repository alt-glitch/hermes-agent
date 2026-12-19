"""The renderer negotiates a WebRTC session through the profile that owns the chat.
The RPC carries the offer and answer, never the live provider credential or media."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveVoiceStatus:
    mode: Literal["chained", "gpt-live"]
    available: bool
    """Whether the profile has credentials for GPT-Live, regardless of selected mode."""
    model: str
    voice: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveVoiceMessage:
    role: Literal["user", "assistant"]
    text: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveVoiceOffer:
    sdp: str
    history: tuple[LiveVoiceMessage, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class LiveVoiceAnswer:
    sdp: str


@dataclass(frozen=True, slots=True, kw_only=True)
class WakeControl:
    """One claim per connection. Feed 16 kHz mono signed little-endian PCM, or poll for local capture."""

    action: Literal["status", "start", "feed", "stop"] = "status"
    token: str = ""
    pcm: str = ""
    persist: bool = False
    """The terminal's explicit `/wake on` or `/wake off` (`main`'s `persist: true`): `start` arms even when
    `wake_word.enabled` is off and, once listening, saves it on; `stop` saves it off, whether or not a listener
    ran. Without it, a terminal arms only when the profile enables wake words for the terminal."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WakeStatus:
    enabled: bool
    provider: str
    phrase: str
    capture: Literal["local", "client"]
    start_new_session: bool
    frame_length: int = 0
    token: str = ""
    detected: bool = False
    profile: str = ""
    persisted: bool = False
    """`persist` changed `wake_word.enabled` in config.yaml."""
    stopped: bool = False
    """The answer to the terminal's `stop`: a listener was running and stopped (false: nothing to stop)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DictationControl:
    """Each stream belongs to one microphone take. Partial text stays out of the chat until end."""

    action: Literal["status", "start", "feed", "end", "cancel"] = "status"
    token: str = ""
    pcm: str = ""
    echo_of: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DictationResult:
    provider: str = ""
    sample_rate: int = 0
    frame_length: int = 0
    token: str = ""
    transcript: str = ""
    final: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ElevenLabsVoice:
    voice_id: str
    label: str
    """Its name and category, "Rachel (premade)"."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ElevenLabsVoices:
    """The ElevenLabs account's voices for the `tts.elevenlabs.voice_id` picker (main's
    /api/audio/elevenlabs/voices). Not `available` without a key (`error` ""), with a refused one
    ("unauthorized") or when ElevenLabs did not answer ("unreachable"): the field stays free text."""
    available: bool
    voices: tuple[ElevenLabsVoice, ...]
    error: Literal["", "unauthorized", "unreachable"]

