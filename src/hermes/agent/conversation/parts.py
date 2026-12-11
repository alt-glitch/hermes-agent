"""A user message as typed parts: what each piece of a row is, decided where it enters, never read
back from text.

`Part` is a closed union matched with `match` + `assert_never`. Which parts a message holds says
everything a reader asks of it (typed by a person, a notice and its kind, a relayed note, pictures);
the text a provider is sent and the text a store keeps are made from the parts by `wire` alone.
"""

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.notices import Kind, Notice


class Surface(enum.Enum):
    """Where the person typed: decides how `main` stores attached pictures (hint lines on a terminal
    and a chat, the desktop's `@image:` references in an app)."""

    CLI = "cli"
    APP = "app"
    CHAT = "chat"

    @classmethod
    def of(cls, platform: str) -> Surface:
        return cls.CLI if platform == "cli" else cls.APP if platform in ("tui", "desktop") else cls.CHAT


@dataclass(frozen=True, slots=True)
class Typed:
    """Words from outside Hermes: the person, a platform, a delegated child's brief. Never parsed;
    escaped where it spells the notice tag when the model is sent it."""

    text: str


@dataclass(frozen=True, slots=True)
class Relayed:
    """Outside words a surface writes into the chat itself (a routine's result, another agent's
    message): `main`'s `internal_notification` row. Escaped like `Typed`; never a notice."""

    text: str


@dataclass(frozen=True, slots=True)
class Bare:
    """Hermes' own words in `main`'s form without the envelope: a request `main` sends bare (the
    budget's last call), a steer where the pinned prompt still names the old marker, or a stored
    row of `main`'s whose kind its bracket form names (decoded by `legacy`, once)."""

    kind: Kind
    text: str


@dataclass(frozen=True, slots=True)
class Recalled:
    """What memory recalled for this turn, as fenced for the model: the model's copy only."""

    text: str


@dataclass(frozen=True, slots=True)
class PluginContext:
    """A plugin `turn.start` hook's text: the model's copy only."""

    text: str


class Detail(enum.StrEnum):
    UNNAMED = ""                       # `main`'s plain `[screenshot]`: no detail asked for
    LOW = "low"
    HIGH = "high"
    AUTO = "auto"


@dataclass(frozen=True, slots=True)
class Kept:
    """Bytes kept under the profile (`native-inputs/<sha256>/<name>`); *media_type* read from them by
    Pillow where they entered (None: named by a stored row's text, not read yet)."""

    path: Path
    media_type: str | None


@dataclass(frozen=True, slots=True)
class Linked:
    """A picture by URL, fetched by the provider (a delegated task named it)."""

    url: str


@dataclass(frozen=True, slots=True)
class Inline:
    """A `data:` URL a caller handed in whole; `main` names it in no hint line."""

    media_type: str


@dataclass(frozen=True, slots=True)
class Image:
    """A picture sent as a picture: where it is (*source*), what a provider is sent (*data*: a
    `data:` URL or the URL itself; None once read back from the store, when the replay reads the
    kept bytes again), the detail `main` stored with it, and the desktop's `@image:` reference the
    store keeps instead of a hint line (*shown_as*)."""

    source: Kept | Linked | Inline
    data: str | None = None
    detail: Detail = Detail.UNNAMED
    shown_as: str | None = None

    @property
    def hinted(self) -> bool:
        """`main` names it in a text line (`[Image attached at: ...]`, `[Image attached: <url>]`)."""
        return not isinstance(self.source, Inline)

    @property
    def named(self) -> str:
        """The path or URL its hint line names ("" for an inline picture)."""
        match self.source:
            case Kept(path):
                return str(path)
            case Linked(url):
                return url
            case Inline():
                return ""


@dataclass(frozen=True, slots=True)
class ImageText:
    """A picture the model reads about instead of seeing (`main`'s description or reference text,
    made where the image entered). *shown_as*: the `@image:` reference the store keeps for it;
    *on_row*: the text is also on the stored row (a terminal's; a chat stores the words alone)."""

    path: Path
    text: str
    shown_as: str | None = None
    on_row: bool = True


@dataclass(frozen=True, slots=True)
class Unattached:
    """A file the person attached that could not be sent as a picture: only its `@image:` reference
    on the stored row of a desktop message."""

    shown_as: str


@dataclass(frozen=True, slots=True)
class Earlier:
    """A row stored without parts (`main`'s, an earlier build's, or one `main` edited), as `legacy`
    read it once at the store's boundary: its text as the model was sent it (*sent*) and as clients
    show it (*shown*), both kept byte for byte; the notice *kind* its text opens with, if any;
    whether a person typed it as a turn's request; and, when it held pictures in `main`'s stored
    form, the text cut where each stood (*pieces*), so the replay can send them again."""

    sent: str
    shown: str
    kind: Kind | None
    by_person: bool
    unrecalled: str                    # *sent* without any recall fenced onto it (*sent* when none was)
    pieces: tuple[str | Image, ...] = ()
    ref: str | None = None             # what `main`'s form named (a delegation's id)


Part = Typed | Relayed | Bare | Notice | Recalled | PluginContext | Image | ImageText | Unattached | Earlier


@dataclass(frozen=True, slots=True)
class UserMessage:
    """One user row: its parts in order, and the surface it came from. `Notice`s that ride in front
    of the words (a cron run's) are leading parts; recall and plugin context trailing ones."""

    parts: tuple[Part, ...]

    @classmethod
    def typed(cls, text: str) -> UserMessage:
        return cls((Typed(text),))

    @classmethod
    def notice(cls, notice: Notice) -> UserMessage:
        return cls((notice,))

    def plus(self, *parts: Part) -> UserMessage:
        return UserMessage((*self.parts, *parts))

    # --- what readers ask, instead of matching text -------------------------------------------

    @property
    def words(self) -> str:
        """The person's own words in this row, as typed ("" when it holds none)."""
        return "\n\n".join(p.text if isinstance(p, Typed) else p.shown for p in self.parts
                           if isinstance(p, Typed) or (isinstance(p, Earlier) and p.by_person))

    @property
    def kind(self) -> Kind | None:
        """The notice kind this row is (its first notice's or bare form's), None for a person's row."""
        for part in self.parts:
            if isinstance(part, Notice | Bare):
                return part.kind
            if isinstance(part, Earlier):
                return part.kind
        return None

    @property
    def user_typed(self) -> bool:
        """Typed by a person as a turn's request: words and no notice, or words behind a redirect's
        context. A steer is the person's words too, delivered mid-turn, never a request."""
        if any(isinstance(p, Earlier) for p in self.parts):
            return all(p.by_person for p in self.parts if isinstance(p, Earlier))
        kind = self.kind
        return (kind is None or kind is Kind.REDIRECT) and not any(isinstance(p, Relayed) for p in self.parts) \
            and any(isinstance(p, Typed | Image | ImageText) for p in self.parts)

    def without_recall(self) -> UserMessage:
        """This row as the person wrote it to the model: no recalled memory fenced on (what a memory
        provider is shown of the conversation)."""
        parts: list[Part] = []
        for part in self.parts:
            if isinstance(part, Recalled):
                continue
            if isinstance(part, Earlier):
                part = Earlier(part.unrecalled, part.shown, part.kind, part.by_person, part.unrecalled, part.pieces,
                               part.ref)
            parts.append(part)
        return UserMessage(tuple(parts))

    @property
    def about(self) -> tuple[tuple[Kind, str | None], ...]:
        """Each notice this row holds, as (kind, ref)."""
        out: list[tuple[Kind, str | None]] = []
        for part in self.parts:
            if isinstance(part, Notice):
                out.append((part.kind, part.ref))
            elif isinstance(part, Earlier) and part.kind is not None:
                out.append((part.kind, part.ref))
        return tuple(out)

    @property
    def images(self) -> tuple[Image, ...]:
        """Its pictures, in order (a stored row's included)."""
        return tuple(i for p in self.parts for i in ((p,) if isinstance(p, Image) else
                                                      p.pieces if isinstance(p, Earlier) else ())
                     if isinstance(i, Image))


def notices_of(messages: Sequence[UserMessage]) -> tuple[Notice, ...]:
    return tuple(p for m in messages for p in m.parts if isinstance(p, Notice))
