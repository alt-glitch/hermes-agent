"""`Plugin.sessions`: read-only facts about the profile's stored sessions, for plugin code.

Every read opens `state.db` read-only and answers None or empty when the database is missing, locked or of
another schema, so a plugin's read can never stop a launch or a tool call (hermes-tern's rule). A
conversation's lineage is the store's own rule (`hermes.store.lineage`).
"""

import contextlib
import json
import sqlite3
from collections.abc import Generator, Sequence
from pathlib import Path
from typing import Any

from hermes_plugin import SessionFacts

from hermes.store import lineage
from hermes.store.queries import Archived, Hidden, SessionQuery, Sources, select


class StoredSessions:
    def __init__(self, home_path: Path) -> None:
        self.db = home_path / "state.db"

    @contextlib.contextmanager
    def _conn(self) -> Generator[sqlite3.Connection]:
        conn = sqlite3.connect(f"{self.db.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _read(self, query: str, args: Sequence[Any] = ()) -> list[sqlite3.Row]:
        if not self.db.is_file():
            return []
        try:
            with self._conn() as conn:
                return conn.execute(query, tuple(args)).fetchall()
        except sqlite3.Error:
            return []

    def get(self, session_id: str) -> SessionFacts | None:
        rows = self._read("SELECT id, source, created_source, display_name, cwd, parent_session_id, started_at,"
                          " model_config FROM sessions WHERE id = ?", (session_id,))
        if not rows:
            return None
        row = rows[0]
        config = _json(row["model_config"])
        parent = row["parent_session_id"] or ""
        delegated = bool(parent) and (config.get("_delegate_from") == parent or row["source"] == "tool")
        return SessionFacts(id=row["id"], source=row["source"] or "", title=row["display_name"] or "",
                            cwd=row["cwd"] or "", parent=parent, delegated=delegated,
                            client=row["created_source"] or "", started_at=float(row["started_at"] or 0.0))

    def lineage(self, session_id: str) -> tuple[str, ...]:
        rows = self._read(f"WITH RECURSIVE {lineage.CONVERSATION} SELECT s.id FROM conversation c"
                          " JOIN sessions s ON s.id = c.id ORDER BY s.started_at, s.id", (session_id,))
        return tuple(r["id"] for r in rows) or ((session_id,) if session_id else ())

    def delegator(self, session_id: str) -> str:
        seen = {session_id}
        current = session_id
        while (facts := self.get(current)) is not None and facts.delegated and facts.parent not in seen:
            seen.add(facts.parent)
            current = facts.parent
        return current

    def resolve(self, name_or_id: str) -> str | None:
        if not name_or_id or not self.db.is_file():
            return None
        try:
            with self._conn() as conn:
                from hermes.store.sessions import resolve_id

                found = resolve_id(conn, name_or_id)
                if found is None:
                    row = conn.execute("SELECT id FROM sessions WHERE display_name = ? ORDER BY started_at DESC",
                                       (name_or_id,)).fetchone()
                    found = row["id"] if row else None
                if found is None:
                    return None
                tip = conn.execute(f"WITH RECURSIVE {lineage.CONVERSATION} SELECT s.id FROM conversation c"
                                   " JOIN sessions s ON s.id = c.id ORDER BY s.started_at DESC, s.id DESC",
                                   (found,)).fetchone()
                return tip["id"] if tip else found
        except sqlite3.Error:
            return None

    def latest(self, sources: Sequence[str] = ()) -> str | None:
        """The most recently active conversation of *sources* (every one, hidden and archived too, when none is
        named), by the session query (`hermes.store.queries`), resolved to its live tip."""
        if not self.db.is_file():
            return None
        q = SessionQuery(filters=(Sources(tuple(sources), exclude=not sources), Hidden(None), Archived(None)),
                         limit=1)
        try:
            with self._conn() as conn:
                found = select(conn, q).ids
        except sqlite3.Error:
            return None
        return self.resolve(found[0]) if found else None


def _json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        with contextlib.suppress(ValueError):
            value = json.loads(raw)
            return value if isinstance(value, dict) else {}
    return {}
