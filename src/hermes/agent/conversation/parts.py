"""Every row of a conversation as a typed message: what each piece of a row is, decided where it enters
(or where compaction writes it), never read back from text.

`Message = UserMessage | AssistantMessage | ToolResult`. Each holds a closed union of parts matched with `match` +
`assert_never`. Which parts a message holds says everything a reader asks of it (typed by a person, a notice
and its kind, pictures, a compaction's summary, a tool result compaction shortened); the text a provider is
sent and the text a store keeps are made from the parts by `wire` alone. A row stored without parts is read
from its text once, by `legacy`, into the same values (with its text kept byte for byte).
"""

import enum
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.agent.notices import Kind, Notice
from hermes.core.edits import FileEdit
from hermes.core.json import JsonObject
from hermes.core.program import Program
from hermes.model import Finish
from hermes.tools import DeniedBy, Status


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
class Upload:
    """A staged file as the sending client identified it. The model never receives these ids."""

    id: str
    name: str
    mime: str


@dataclass(frozen=True, slots=True)
class Typed:
    """Words from outside Hermes: the person, a platform, a delegated child's brief. Never parsed;
    escaped where it spells the notice tag when the model is sent it."""

    text: str
    uploads: tuple[Upload, ...] = ()
    widget: str | None = None  # Source file of an explicitly confirmed inline widget request.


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
    """What memory recalled for this turn, as fenced for the model (a rendered `Kind.MEMORY` notice, its body
    neutralised there): the model's copy only."""

    text: str


@dataclass(frozen=True, slots=True)
class PluginContext:
    """A skill or plugin's context for the model's copy of this user message only (a skill body, an `@file`
    reference's contents, a plugin hook's text): outside words, escaped like `Typed` where they spell the notice
    tag."""

    text: str
    skill_revision: str | None = None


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


class Layout(enum.Enum):
    """Where a compaction's summary sits (`main`'s three carrier shapes)."""

    OWN_ROW = "own"                    # a row of its own: the summary, then the end line
    AHEAD = "ahead"                    # ahead of a kept user row: summary, end line, the row's own text
    MERGED = "merged"                  # merged into a kept row: its text under the prior header, then the summary


@dataclass(frozen=True, slots=True)
class Summary:
    """A compaction's summary on its carrier row. *text*: the summary as compaction wrote it (the prefix,
    the body, the archive list, the skill rule); *body*: the summary alone, what the next compaction
    updates; *layout* and *prior*: where it sits and the kept row's own text when it shares one (with
    that row's *prior_kind*, a notice kind or None for a person's words); *restated*: a request said
    again after it while it was still being worked on (`main`'s in-progress frame); *archives*: the
    `cache/pruned/<name>` originals it names; *skills*: the skills its `[SKILL_PRUNED: ...]` markers name;
    *raw*: the row's text exactly, when read from a row stored without parts (`legacy`), which is then
    what is sent."""

    text: str
    body: str
    layout: Layout = Layout.OWN_ROW
    prior: str = ""
    prior_kind: Kind | None = None
    restated: str = ""                 # "": none
    archives: tuple[str, ...] = ()
    skills: tuple[str, ...] = ()
    raw: str | None = None


@dataclass(frozen=True, slots=True)
class Restated:
    """A request said again after a summary, in its own user row or ahead of a steer (`main`'s
    in-progress frame around the words)."""

    text: str


Part = (Typed | Relayed | Bare | Notice | Recalled | PluginContext | Image | ImageText | Unattached | Earlier | Summary
        | Restated)


@dataclass(frozen=True, slots=True)
class UserMessage:
    """One user row: its parts in order, and the surface it came from. `Notice`s that ride in front
    of the words (a cron run's) are leading parts; recall and plugin context trailing ones."""

    parts: tuple[Part, ...]

    @classmethod
    def typed(cls, text: str, *, uploads: tuple[Upload, ...] = (), widget: str | None = None) -> UserMessage:
        return cls((Typed(text, uploads, widget),))

    @classmethod
    def literal(cls, content: str, api_content: str | None) -> UserMessage:
        """An edited user row. Preserve both copies without interpreting embedded instructions."""
        sent = api_content if api_content is not None else content
        return cls((Earlier(sent, content, None, True, sent),))

    @classmethod
    def notice(cls, notice: Notice) -> UserMessage:
        return cls((notice,))

    def with_context(self, text: str, *, skill_revision: str | None = None) -> UserMessage:
        """Attach context without changing the person's words read back from history."""
        return self.plus(PluginContext(text, skill_revision))

    @property
    def skill(self) -> PluginContext | None:
        """Only a dispatched skill carries a revision. Plain slash text and plugin notes do not."""
        return next((p for p in self.parts if isinstance(p, PluginContext) and p.skill_revision), None)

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
        """The notice kind this row is (its first notice's or bare form's), None for a person's row. A
        notice that only rides on the model's copy (`Notice.rides`) beside other parts does not make
        the row Hermes'."""
        parts = [p for p in self.parts if not (isinstance(p, Notice) and p.rides)] or self.parts
        for part in parts:
            if isinstance(part, Notice | Bare):
                return part.kind
            if isinstance(part, Earlier):
                return part.kind
            if isinstance(part, Summary | Restated):
                return Kind.COMPACTION         # Hermes' own words around a compaction, as `main` reads them
        return None

    @property
    def user_typed(self) -> bool:
        """Typed by a person as a turn's request: words and no notice, or words behind a redirect's
        context. A steer is the person's words too, delivered mid-turn, never a request."""
        if any(isinstance(p, Summary | Restated) for p in self.parts):
            return False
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
            match part:
                case Notice(kind=kind, ref=ref) | Earlier(kind=Kind() as kind, ref=ref):
                    out.append((kind, ref))
                case _:
                    pass
        return tuple(out)

    @property
    def images(self) -> tuple[Image, ...]:
        """Its pictures, in order (a stored row's included)."""
        return tuple(i for p in self.parts for i in ((p,) if isinstance(p, Image) else
                                                      p.pieces if isinstance(p, Earlier) else ())
                     if isinstance(i, Image))


def notices_of(messages: Sequence[UserMessage]) -> tuple[Notice, ...]:
    return tuple(p for m in messages for p in m.parts if isinstance(p, Notice))


@dataclass(frozen=True, slots=True)
class Said:
    """The words of a model's reply."""

    text: str


@dataclass(frozen=True, slots=True)
class Thought:
    """A reply's reasoning text, kept for display and for the wires that send it back."""

    text: str


@dataclass(frozen=True, slots=True)
class Call:
    """A tool call the model made: its id, the tool's name, the arguments as the provider wrote them."""

    id: str
    name: str
    arguments: str


AssistantPart = Said | Thought | Call | Summary


@dataclass(frozen=True, slots=True)
class AssistantMessage:
    """One assistant row: what the model said, thought and called, and how its reply finished (None
    for a row Hermes made, a carrier). A compaction's summary merged into it is a `Summary` part."""

    parts: tuple[AssistantPart, ...]
    finish: Finish | None = None

    @property
    def text(self) -> str:
        return "".join(p.text for p in self.parts if isinstance(p, Said))

    @property
    def calls(self) -> tuple[Call, ...]:
        return tuple(p for p in self.parts if isinstance(p, Call))


class StubKind(enum.Enum):
    """How compaction shortened a tool result."""

    STUB = "stub"                      # one line saying what the call did
    EXCERPT = "excerpt"                # an unread result's line with its head and tail
    DEMOTED = "demoted"                # a stale kept result, demoted at a compaction
    DUPLICATE = "duplicate"            # the same output as a newer call
    ARCHIVED = "archived"              # a summarized result whose stub could not be made
    CLEARED = "cleared"                # `main`'s old placeholder
    NO_PICTURES = "no_pictures"        # its pictures replaced by a placeholder


@dataclass(frozen=True, slots=True)
class Stub:
    """A tool result compaction shortened: what the model is now sent (*content*: text, or the part
    list of a result whose pictures were taken out), the archive holding the original (*archive*, the
    path the model's `read_file` names; None until saved, or when saving failed), the skills whose
    loss its marker states, and whether the call had failed (a `skill_view` that loaded nothing)."""

    kind: StubKind
    content: str | tuple[JsonObject, ...]
    archive: str | None = None
    skills: tuple[str, ...] = ()
    failed: bool = False
    ruled: bool = False                # carries the skill rule (`main`'s stubs did; this build's summary does)


@dataclass(frozen=True, slots=True)
class Output:
    """A tool result as the tool returned it: text, or `main`'s part list (text and pictures)."""

    content: str | tuple[JsonObject, ...]


@dataclass(frozen=True, slots=True)
class Ending:
    """How a call ended (the tools' `Status`), who refused it when it was denied, and how long it ran (None for a
    synthetic answer, or a row recorded before durations were)."""

    status: Status
    denied_by: DeniedBy | None = None
    took: float | None = None
    stopped: bool = False   # it returned because its turn was stopped


@dataclass(frozen=True, slots=True)
class ToolResult:
    """One tool row: the call it answers, the tool's name, its body (as returned, or shortened by a
    compaction) and how the call ended (the tools lead's `Status`)."""

    call: str
    name: str
    body: Output | Stub
    ended: Ending | None = None  # Older rows may have no recorded outcome.
    edits: tuple[FileEdit, ...] = ()
    program: Program | None = None  # the calls a code-mode program made (display only; the model never sees it)

    @property
    def content(self) -> str | tuple[JsonObject, ...]:
        return self.body.content

    @property
    def state(self) -> Status | None:
        return self.ended.status if self.ended is not None else None


Message = UserMessage | AssistantMessage | ToolResult


def summary_of(message: Message) -> Summary | None:
    """The compaction summary a row carries, if it is a carrier."""
    parts = () if isinstance(message, ToolResult) else message.parts
    return next((p for p in parts if isinstance(p, Summary)), None)


def stub_of(message: Message) -> Stub | None:
    """The stub a tool row was shortened to, if compaction shortened it."""
    return message.body if isinstance(message, ToolResult) and isinstance(message.body, Stub) else None
