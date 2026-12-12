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
