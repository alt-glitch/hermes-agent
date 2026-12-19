"""The desktop's view of one profile's private display. No address or credentials cross the wire."""

from dataclasses import dataclass, field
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
    installable: bool = False
    """The blocker is this Linux host's missing Screen packages, which `display.install` can add."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DisplayInstallPlan:
    """What installing the Screen's packages on this gateway host runs (main's `install_command`)."""

    command: str | None
    """As the person would type it, sudo-prefixed unless Hermes runs as root. None: no supported package manager."""
    needs_password: bool
    """sudo on this host asks for a password (its `-n` probe was refused)."""
    refusal: str | None = None
    """Why it cannot run here (not Linux, no package manager, a Screen that would live in a terminal sandbox)."""
    running: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class StartDisplayInstall:
    password: str | None = field(default=None, repr=False)
    """sudo's password on the gateway host, when the plan says it asks. Handed to sudo once; never stored or logged."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadDisplayInstall:
    after: int = 0
    """The `next` of the last read: only lines after it come back."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DisplayInstallLog:
    lines: tuple[str, ...]
    next: int
    running: bool
    code: int | None
    """The package manager's exit code once it ended; -1 no password, -2 no sudo on the host, -9 out of time."""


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
