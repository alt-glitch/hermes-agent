"""Desktop's view of a log on the connected machine. A client only receives a handle."""

from dataclasses import dataclass

from hermes.agent.conversation.foreign import ForeignSource, ForeignTurn
from hermes.rpc.types import Cursor, SessionId


@dataclass(frozen=True, slots=True)
class ListForeign:
    source: ForeignSource | None = None
    after: Cursor | None = None
    limit: int = 25


@dataclass(frozen=True, slots=True)
class ForeignRef:
    handle: str


@dataclass(frozen=True, slots=True)
class ForeignSession:
    handle: str
    source: ForeignSource
    label: str
    title: str
    cwd: str | None
    modified: float
    turn_count: int
    excerpt: str


@dataclass(frozen=True, slots=True)
class ForeignPage:
    sessions: tuple[ForeignSession, ...]
    next: Cursor | None
    host: str
    unreadable: int


@dataclass(frozen=True, slots=True)
class ForeignPreview:
    messages: tuple[ForeignTurn, ...]
    total: int
    truncated: bool
    already_imported: SessionId | None


@dataclass(frozen=True, slots=True)
class ForeignImport:
    session: SessionId
    already_imported: bool
