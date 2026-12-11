"""Read-only looks at `state.db` that never fail: plugin code asks them (`Plugin.sessions`), and a plugin's read
must never stop a launch or a tool call (hermes-tern's rule). Each read opens the file read-only and answers
None or empty when it is missing, locked or of another schema. Rows are decoded here, once, into `SessionHead`.
"""

import contextlib
import json
import sqlite3
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from pathlib import Path

from hermes.core.ids import InvalidId, SessionId, stored_session_id
from hermes.store import lineage
from hermes.store.sessions import resolve_id


@dataclass(frozen=True, slots=True)
class SessionHead:
    """What a `sessions` row says about where a session came from. Text columns a row leaves NULL read as ""."""

    id: SessionId
    source: str
    client: str                # `created_source`: the surface that made the row
    title: str                 # `display_name`: the chat's name as the platform gave it
    cwd: str
    parent: str                # the session this one continues or was delegated from ("" for none)
    delegated: bool            # a subagent's row: its parent handed it a task
    started_at: float


class Peek:
    def __init__(self, home_path: Path) -> None:
        self.db = home_path / "state.db"

    @contextlib.contextmanager
    def _conn(self) -> Generator[sqlite3.Connection]:
        conn = sqlite3.connect(f"{self.db.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0)
        try:
            yield conn
        finally:
            conn.close()

    def _ask[T](self, read: Callable[[sqlite3.Connection], T], empty: T) -> T:
        if not self.db.is_file():
            return empty
        try:
            with self._conn() as conn:
                return read(conn)
        except sqlite3.Error, InvalidId:  # a file another writer left odd is no answer, never an error
            return empty

    def head(self, session_id: str) -> SessionHead | None:
        return self._ask(lambda conn: _head(conn, session_id), None)

    def lineage(self, session_id: str) -> tuple[SessionId, ...]:
        """Every row of the session's conversation, oldest first."""
        rows = self._ask(lambda conn: conn.execute(
            f"WITH RECURSIVE {lineage.CONVERSATION} SELECT s.id FROM conversation c JOIN sessions s ON s.id = c.id"
            " ORDER BY s.started_at, s.id", (session_id,)).fetchall(), [])
        return tuple(stored_session_id(r[0]) for r in rows)

    def resolve(self, name_or_id: str) -> SessionId | None:
        """The live tip of the conversation an id, a unique id prefix or a chat's name names."""
        if not name_or_id:
            return None
        return self._ask(lambda conn: _resolve(conn, name_or_id), None)

    def latest(self, sources: Sequence[str] = ()) -> SessionId | None:
        """The tip of the most recently active conversation (of *sources*, when given)."""
        where = f" AND source IN ({','.join('?' * len(sources))})" if sources else ""

        def read(conn: sqlite3.Connection) -> SessionId | None:
            row = conn.execute(f"WITH RECURSIVE {lineage.WALK}, {lineage.ACTIVITY} SELECT id FROM sessions"
                               f" JOIN lineage_activity ON root = id WHERE 1{where}"
                               " ORDER BY at DESC, started_at DESC LIMIT 1", tuple(sources)).fetchone()
            return None if row is None else _resolve(conn, row[0])

        return self._ask(read, None)


def _head(conn: sqlite3.Connection, session_id: str) -> SessionHead | None:
    row = conn.execute("SELECT id, source, created_source, display_name, cwd, parent_session_id, started_at,"
                       " model_config FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        return None
    sid, source, client, title, cwd, parent, started, config = row
    parent = parent or ""
    delegated = bool(parent) and (_delegated_from(config) == parent or source == "tool")
    return SessionHead(id=stored_session_id(sid), source=source or "", client=client or "", title=title or "",
                       cwd=cwd or "", parent=parent, delegated=delegated, started_at=float(started or 0.0))


def _delegated_from(raw: object) -> object:
    """`model_config._delegate_from`: the parent a delegation stamped on its child's row."""
    if isinstance(raw, str):
        with contextlib.suppress(ValueError):
            value = json.loads(raw)
            return value.get("_delegate_from") if isinstance(value, dict) else None
    return None


def _resolve(conn: sqlite3.Connection, name_or_id: str) -> SessionId | None:
    found = resolve_id(conn, name_or_id)
    if found is None:
        row = conn.execute("SELECT id FROM sessions WHERE display_name = ? ORDER BY started_at DESC",
                           (name_or_id,)).fetchone()
        found = row[0] if row else None
    if found is None:
        return None
    tip = conn.execute(f"WITH RECURSIVE {lineage.CONVERSATION} SELECT s.id FROM conversation c"
                       " JOIN sessions s ON s.id = c.id ORDER BY s.started_at DESC, s.id DESC", (found,)).fetchone()
    return stored_session_id(tip[0] if tip else found)
