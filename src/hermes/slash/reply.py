"""What a slash command answers, as a value: lines with a tone, and at most one effect the surface
applies (exit, start over, send text...). The surface renders tones in its own way (skin colors in
the terminal, plain text in a chat app), so handlers never print.

A surface prints a reply's lines first, then applies its effect. `Effect.CONFIRM` carries a
`Confirm`: the surface asks its question in its own way (a modal, a chat message) and hands the
answer to `hermes.slash.dispatch.answer`, which says what to print and do next.
"""

import enum
from collections.abc import Mapping, MutableSequence, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Protocol

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.core.i18n import Strings
    from hermes.slash.registry import SlashCommand, Surface


class Tone(enum.StrEnum):
    PLAIN = "plain"
    DIM = "dim"
    BOLD = "bold"
    ACCENT = "accent"      # the skin's accent: names, labels, headlines
    ERROR = "error"
    WARN = "warn"
    OK = "ok"


@dataclass(frozen=True, slots=True)
class Span:
    text: str
    tone: Tone = Tone.PLAIN


Line = tuple[Span, ...]


class SkillLine(str):
    """A dispatched skill in the editable text queue. Only a verified retry carries its previous context."""

    revision: str
    replay: str | None

    def __new__(cls, text: str, revision: str, replay: str | None = None) -> SkillLine:
        line = super().__new__(cls, text)
        line.revision = revision
        line.replay = replay
        return line


class Effect(enum.Enum):
    NONE = "none"
    EXIT = "exit"                  # leave the chat (`payload` "delete" also deletes the session)
    NEW_SESSION = "new_session"    # start a new conversation (`payload`: its title, already cleaned)
    CLEAR = "clear"                # clear the screen, reprint the banner, start a new conversation
    REDRAW = "redraw"              # repaint the whole screen
    SUBMIT = "submit"              # send `payload` as the next turn
    SKILL = "skill"                # resolve the skill command when its own turn starts
    QUEUE = "queue"                # send `payload` after the running turn (at once when idle)
    STEER = "steer"                # give `payload` to the running turn
    INTERRUPT = "interrupt"        # stop the running turn
    SETTING = "setting"            # a display setting changed (`payload` names it): repaint what shows it
    RESUME = "resume"              # switch to the stored conversation `payload`, then show its history
    DRAFT = "draft"                # put `payload` in the composer for the user to edit and send
    CONFIRM = "confirm"            # ask `Reply.confirm`'s question first
    PICK = "pick"                  # ask `Reply.pick`'s question, then run the line again with the answer
    COMMANDS = "commands"          # the commands this surface offers changed (`/reload skills`): list them again


EFFECTS = frozenset(Effect)


@dataclass(frozen=True, slots=True)
class Choice:
    key: str        # what the surface gives back: a confirm's "once", "always", "cancel"; a pick's value
    label: str
    detail: str


@dataclass(frozen=True, slots=True)
class Confirm:
    """A destructive command waiting for a yes. `then` is the line to run once the user agrees (the
    command again with its skip word); `setting` names the `approvals.*` key "always" turns off."""

    command: str
    title: str
    detail: str
    choices: tuple[Choice, ...]
    then: str
    setting: str


@dataclass(frozen=True, slots=True)
class Pick:
    """A command that needs one of *choices* before it can answer (a plugin's `ask_choice`). The surface asks,
    then runs the same line again with `picked` plus the chosen key, or plus "" when the user cancelled; the
    command answers its earlier questions from `picked` and may ask the next one."""

    title: str
    choices: tuple[Choice, ...]
    picked: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Reply:
    lines: tuple[Line, ...] = ()
    effect: Effect = Effect.NONE
    payload: str = ""
    confirm: Confirm | None = None
    pick: Pick | None = None
    word_wrap: bool = False   # a line too wide breaks between words (main printed it through Rich),
    #                           else at the terminal's edge

    @classmethod
    def say(cls, *lines: str | Line, tone: Tone = Tone.PLAIN, effect: Effect = Effect.NONE,
            payload: str = "", word_wrap: bool = False) -> Reply:
        """One line per argument; a str becomes one span in *tone*."""
        return cls(tuple(((Span(line, tone),) if line else ()) if isinstance(line, str) else line
                         for line in lines), effect, payload, word_wrap=word_wrap)

    @classmethod
    def indented(cls, *lines: str, tone: Tone = Tone.PLAIN, effect: Effect = Effect.NONE, payload: str = "") -> Reply:
        """Main's usual shape: each line two spaces in, the text in *tone*."""
        return cls(tuple(indent(line, tone) for line in lines), effect, payload)

    def plain(self) -> str:
        return "\n".join("".join(span.text for span in line) for line in self.lines)

    def then(self, other: Reply) -> Reply:
        """This reply's lines, then *other*'s lines and effect."""
        return Reply((*self.lines, *other.lines), other.effect, other.payload, other.confirm, other.pick,
                     other.word_wrap)


def indent(text: str, tone: Tone = Tone.PLAIN) -> Line:
    return (Span("  "), Span(text, tone)) if text else ()


def number(token: str) -> int | None:
    """A whole number typed as one token; None for anything `int` would refuse though `str.isdigit` passes
    it (`²`, digit runs past `int`'s length limit) and for anything else."""
    if not token.isdigit():
        return None
    try:
        return int(token)
    except ValueError:
        return None


class Host(Protocol):
    """What every surface offers its slash commands. A handler that needs more names a capability
    Protocol over this one (`Queued`, `Rewinds`, `reports.Reports`...); a surface's table binds only
    the groups its host type has every member for (`table.bind`)."""

    surface: Surface
    home: Home
    config: Mapping[str, Any]     # the profile's effective config as the session started
    environ: Mapping[str, str]
    strings: Strings
    cwd: Path

    @property
    def busy(self) -> bool: ...

    @property
    def session_id(self) -> str | None: ...

    def messages(self) -> Sequence[Mapping[str, Any]]: ...

    def setting(self, name: str) -> Any: ...

    def set_setting(self, name: str, value: Any) -> None: ...


class Workdirs(Host, Protocol):
    def workdir(self) -> Path:
        """The folder the conversation works in."""
        ...


class Queued(Host, Protocol):
    """A host whose prompts wait for the next turn in a list the queue verbs may change."""

    @property
    def queued(self) -> MutableSequence[str]: ...

    def expand(self, text: str) -> str:
        """*text* with the surface's own placeholders (a collapsed paste) replaced by what they stand for."""
        ...


@dataclass(frozen=True, slots=True)
class RetryTarget:
    """The last human request, before its exchange is removed. Notices and recall are excluded."""

    content: object
    attachments: bool = False


class Rewinds(Host, Protocol):
    """A host whose conversation can take back its newest user turns (`/undo`, `/retry`)."""

    def retry_target(self) -> RetryTarget | None: ...

    def rewind(self, turns: int) -> tuple[int, str, int] | None:
        """Take back the newest *turns* user turns, fewer when the conversation has fewer: (turns taken
        back, the oldest removed user message, rows removed); None when it has no user turn."""
        ...


class Call[H: Host](NamedTuple):
    """One run of a handler. `H` names the host capabilities the handler needs; a call for a richer
    host is a call for a poorer one (covariant). A NamedTuple, not a dataclass: a frozen dataclass's
    synthesized `__replace__` takes its fields as parameters, which makes `H` invariant to the checker."""

    command: SlashCommand
    typed: str                  # the name as typed, without the slash
    args: str
    host: H
