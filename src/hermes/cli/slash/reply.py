"""What a slash command answers, as a value: lines with a tone, and at most one effect the surface
applies (exit, start over, send text...). The surface renders tones in its own way (skin colors in
the terminal, plain text in a chat app), so handlers never print."""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from hermes.cli.i18n import Strings
    from hermes.cli.slash.registry import SlashCommand, Surface
    from hermes.core.home import Home


class Tone(enum.StrEnum):
    PLAIN = "plain"
    DIM = "dim"
    BOLD = "bold"
    ACCENT = "accent"      # the skin's accent: names, labels
    ERROR = "error"
    WARN = "warn"
    OK = "ok"


@dataclass(frozen=True, slots=True)
class Span:
    text: str
    tone: Tone = Tone.PLAIN


Line = tuple[Span, ...]


class Effect(enum.Enum):
    NONE = "none"
    EXIT = "exit"                  # leave the chat (`payload` "delete" also deletes the session)
    NEW_SESSION = "new_session"    # start a new conversation (`payload`: its title)
    CLEAR = "clear"                # clear the screen, then start a new conversation
    REDRAW = "redraw"
    SUBMIT = "submit"              # send `payload` as the next turn
    QUEUE = "queue"                # send `payload` after the running turn
    STEER = "steer"                # give `payload` to the running turn
    INTERRUPT = "interrupt"        # stop the running turn
    SETTING = "setting"            # the surface changed a display setting (`payload` names it)
    RESUME = "resume"              # switch to the stored conversation `payload`


@dataclass(frozen=True, slots=True)
class Reply:
    lines: tuple[Line, ...] = ()
    effect: Effect = Effect.NONE
    payload: str = ""

    @classmethod
    def say(cls, *lines: str | Line, tone: Tone = Tone.PLAIN, effect: Effect = Effect.NONE,
            payload: str = "") -> Reply:
        return cls(tuple((Span(line, tone),) if isinstance(line, str) else line for line in lines), effect, payload)

    def plain(self) -> str:
        return "\n".join("".join(span.text for span in line) for line in self.lines)


class Host(Protocol):
    """What a surface offers its slash commands."""

    surface: Surface
    home: Home
    config: Mapping[str, Any]
    strings: Strings
    cwd: Path

    @property
    def busy(self) -> bool: ...

    @property
    def session_id(self) -> str | None: ...

    def messages(self) -> Sequence[Mapping[str, Any]]: ...

    def setting(self, name: str) -> Any: ...

    def set_setting(self, name: str, value: Any) -> None: ...


@dataclass(frozen=True, slots=True)
class Call:
    command: SlashCommand
    typed: str                  # the name as typed, without the slash
    args: str
    host: Host
    extra: Mapping[str, Any] = field(default_factory=dict)
