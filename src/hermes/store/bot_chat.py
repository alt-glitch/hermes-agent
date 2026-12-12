"""The one session named 'Bot Chat' in a profile.

A title may live on any segment of an old compressed conversation. Clients address
its root. A deliberate archive releases the title, while an automatic close by an
older gateway must never cost the user the conversation.
"""

import sqlite3
from dataclasses import dataclass
from typing import Final, Literal

from hermes.core.clock import Instant
from hermes.core.ids import SessionId, new_local_session_id
from hermes.store import lineage
from hermes.store.db import Database

TITLE: Final = "Bot Chat"
_RECOVERABLE: Final = ("agent_close", "ws_orphan_reap", "superseded_by_resume", "startup_orphan_reap")


@dataclass(frozen=True, slots=True)
class Opened:
    root: SessionId
    created: bool


@dataclass(frozen=True, slots=True)
class Holder:
    row: SessionId
    root: SessionId
    tip: SessionId
    hidden: bool
    archived: bool
    retired: bool


def holder(conn: sqlite3.Connection) -> Holder | None:
    row = conn.execute("SELECT id, hidden, archived, auto_archived FROM sessions WHERE title = ?", (TITLE,)).fetchone()
    if row is None:
        return None
    key, hidden, archived, automatic = row
    root = lineage.root_of(conn, SessionId(key))
    if root is None:
        raise LookupError("Bot Chat lost its session during lookup")
    tip = lineage.members(conn, root)[-1]
    retired = False
    if archived and not automatic:
        reason, = conn.execute("SELECT end_reason FROM sessions WHERE id = ?", (tip,)).fetchone()
        retired = reason not in _RECOVERABLE
    return Holder(SessionId(key), root, tip, bool(hidden), bool(archived), retired)


def find(db: Database) -> SessionId | None:
    """Look up the current conversation without creating it or changing its flags."""
    def snapshot(conn: sqlite3.Connection) -> SessionId | None:
        # Another process may archive the conversation between reading its title and lineage.
        with conn:
            conn.execute("BEGIN")
            chat = holder(conn)
            return chat.root if chat and not chat.retired else None

    return db.read(snapshot)


def retire(conn: sqlite3.Connection, chat: Holder) -> None:
    """Part of an explicit archive. Keep every message reachable in Archived."""
    conn.execute("UPDATE sessions SET title = NULL, title_source = NULL WHERE id = ?", (chat.row,))
    _mark(conn, chat, archived=True, hidden=False)


def _mark(conn: sqlite3.Connection, chat: Holder, *, archived: bool, hidden: bool) -> None:
    members = lineage.members(conn, chat.root)
    conn.executemany("UPDATE sessions SET archived = ?, auto_archived = 0, hidden = ? WHERE id = ?",
                     [(int(archived), int(hidden), member) for member in members])
    conn.execute("UPDATE sessions SET end_reason = NULL WHERE id = ? AND end_reason IN (?, ?, ?, ?)",
                 (chat.tip, *_RECOVERABLE))


def ensure(db: Database, *, source: Literal["desktop", "cli"]) -> Opened:
    """Resolve and, only if absent, create in the same immediate transaction.

    A desktop open adopts a visible cron-created chat into the roster. A cron
    delivery never makes a chat visible again.
    """
    desktop = source == "desktop"

    def resolve(conn: sqlite3.Connection) -> Opened:
        chat = holder(conn)
        if chat and chat.retired:
            retire(conn, chat)
        elif chat:
            if chat.archived or (desktop and not chat.hidden):
                _mark(conn, chat, archived=False, hidden=desktop or chat.hidden)
            return Opened(chat.root, created=False)

        key = new_local_session_id()
        conn.execute("INSERT INTO sessions (id, source, created_source, started_at, title, title_source, hidden)"
                     " VALUES (?, ?, ?, ?, ?, 'user', ?)",
                     (key, source, source, Instant.now().epoch_seconds, TITLE, int(desktop)))
        return Opened(key, created=True)

    return db.write(resolve)
