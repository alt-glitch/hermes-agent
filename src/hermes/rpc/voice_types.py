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
