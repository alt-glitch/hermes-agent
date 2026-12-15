"""Where the agent runs commands, for the desktop's Tools page (`main`'s `/api/tools/terminal/*`)."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True, kw_only=True)
class TerminalBackend:
    """One place commands can run. `status`: ready; needs_setup (it may still be chosen, `detail` says what is
    missing); unavailable (it cannot run on this machine; `detail` says why)."""

    name: str
    label: str
    description: str
    active: bool
    status: Literal["ready", "needs_setup", "unavailable"]
    detail: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TerminalBackends:
    active: str
    backends: tuple[TerminalBackend, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class SelectTerminalBackend:
    backend: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TerminalBackendSelected:
    backend: str
