"""The desktop's view of one profile's private display. No address or credentials cross the wire."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class DisplayStatus:
    generation: str
    """Changes on every start, stop, takeover or release."""
    running: bool
    control: Literal["agent", "self", "other"]
    width: int
    height: int
    blocker: str | None = None
    """Why this profile cannot start a new screen right now."""
    memory_available_mb: int | None = None
    memory_limit_mb: int | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class DisplayFrame:
    status: DisplayStatus
    jpeg: str | None
    """Base64 JPEG. Empty while another viewer holds the screen."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DisplayChange:
    generation: str


@dataclass(frozen=True, slots=True, kw_only=True)
class DisplayEvent:
    x: int = 0
    y: int = 0
    buttons: int = 0
    scroll: int = 0
    key: str = ""
    pressed: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class DisplayInput:
    generation: str
    events: tuple[DisplayEvent, ...]


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class DisplayPaste:
    """One explicit user paste for the current Screen controller. Plain text, up to 256 KiB."""

    generation: str
    text: str
