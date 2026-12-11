"""What setup asks and what it is answered, as values every client shares.

A run of setup is a sequence of `Step`s, each one `Ask` with the lines shown since the previous step, and
ends in `Done`. The terminal draws them with `main`'s screens; the desktop and the RPC server draw them
their own way and answer with the same `Answer` values. Nothing here reads a terminal or a file.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass, field
from typing import NewType

from hermes.core.secret import Secret

ProviderId = NewType("ProviderId", str)
ModelId = NewType("ModelId", str)
EnvName = NewType("EnvName", str)

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PROVIDER = re.compile(r"[a-z0-9][a-z0-9._-]*")


class Invalid(ValueError):
    """A value that cannot be what it claims to be (an empty model id, a provider id with spaces)."""


def provider_id(raw: str) -> ProviderId:
    text = raw.strip().lower()
    if not _PROVIDER.fullmatch(text):
        raise Invalid(f"not a provider id: {raw!r}")
    return ProviderId(text)


def model_id(raw: str) -> ModelId:
    text = raw.strip()
    if not text or any(ch in text for ch in "\n\r\t"):
        raise Invalid(f"not a model id: {raw!r}")
    return ModelId(text)


def env_name(raw: str) -> EnvName:
    if not _ENV_NAME.fullmatch(raw):
        raise Invalid(f"not an environment variable name: {raw!r}")
    return EnvName(raw)


class Tone(enum.Enum):
    """How a line is meant: the terminal colours it as `main` does, other clients style it their way."""

    PLAIN = "plain"
    HEADER = "header"  # "◆ Title", cyan bold
    INFO = "info"  # `main`'s print_info: two spaces, dim
    SUCCESS = "success"  # "✓ ...", green
    WARNING = "warning"  # "⚠ ...", yellow
    ERROR = "error"  # "✗ ...", red
    BANNER = "banner"  # the magenta box


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    tone: Tone = Tone.PLAIN


# -- what is asked -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Choice:
    """One of several options (a menu). `default` is the row the cursor starts on (also the one marked
    current). `searchable`: the list is long enough to filter by typing."""

    title: str
    options: tuple[str, ...]
    default: int = 0
    description: str = ""
    searchable: bool = False


@dataclass(frozen=True, slots=True)
class Text:
    """A line of text; Enter alone gives `default`."""

    label: str
    default: str = ""


@dataclass(frozen=True, slots=True)
class Masked:
    """A secret typed without echo (an API key, a token), answered with `Keyed`; Enter alone gives an
    empty secret."""

    label: str


@dataclass(frozen=True, slots=True)
class YesNo:
    question: str
    default: bool = True
    description: str = ""


@dataclass(frozen=True, slots=True)
class Checklist:
    """Any number of items; `selected` start ticked."""

    title: str
    items: tuple[str, ...]
    selected: frozenset[int] = frozenset()


@dataclass(frozen=True, slots=True)
class Note:
    """Nothing to answer: the lines in `Step.said` are the point. Answered with `Ack()`."""


@dataclass(frozen=True, slots=True)
class SignIn:
    """Sign in to *provider* (a browser, a device code, a pasted code: the model layer's flow). The client
    runs the sign-in and answers `SignedIn` or `SignInFailed`. `command` is what a person runs to do it
    outside setup."""

    provider: ProviderId
    label: str
    command: str


Ask = Choice | Text | Masked | YesNo | Checklist | Note | SignIn
MENUS = (Choice, YesNo, Checklist)  # the asks `main` draws as full-screen menus (Left goes back from them)


# -- what is answered --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Picked:
    index: int


@dataclass(frozen=True, slots=True)
class Typed:
    text: str


@dataclass(frozen=True, slots=True)
class Keyed:
    """The answer to `Masked`: the typed value is a `Secret` from the keystroke on; it is revealed only
    where it is written into `.env`."""

    value: Secret


@dataclass(frozen=True, slots=True)
class Confirmed:
    yes: bool


@dataclass(frozen=True, slots=True)
class Checked:
    indices: frozenset[int]


@dataclass(frozen=True, slots=True)
class Ack:
    pass


@dataclass(frozen=True, slots=True)
class SignedIn:
    provider: ProviderId


@dataclass(frozen=True, slots=True)
class SignInFailed:
    provider: ProviderId
    lines: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Back:
    """Left arrow: the previous menu again."""


@dataclass(frozen=True, slots=True)
class Cancel:
    """Esc (and Ctrl+C at a menu): stop here; what was already answered stays."""


@dataclass(frozen=True, slots=True)
class Skip:
    """Ctrl+C or end of input at a line prompt (`main` treats it as an empty answer at a key prompt and
    leaves the section elsewhere)."""


Answer = Picked | Typed | Keyed | Confirmed | Checked | Ack | SignedIn | SignInFailed | Back | Cancel | Skip


# -- where a run is ----------------------------------------------------------------------------------


class Outcome(enum.Enum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"  # Esc: "Setup cancelled. Remaining sections were not changed."
    REFUSED = "refused"  # no terminal / --non-interactive: guidance only
    DECLINED = "declined"  # the first-run offer was declined


@dataclass(frozen=True, slots=True)
class Step:
    key: str
    ask: Ask
    said: tuple[Line, ...] = ()
    back: bool = False


@dataclass(frozen=True, slots=True)
class Done:
    outcome: Outcome
    said: tuple[Line, ...] = ()
    code: int = 0
    changed: tuple[str, ...] = field(default=())  # files written, relative to the home
