"""A local snapshot of a Claude Code or Codex conversation, in the existing profile schema."""

import json
import sqlite3
from dataclasses import asdict, dataclass
from typing import Literal

from hermes.core.ids import SessionId, new_session_id
from hermes.store.db import Database
from hermes.store.records import MessageRecord
from hermes.store.sessions import insert_message


@dataclass(frozen=True, slots=True)
class ForeignOrigin:
    tool: Literal["claude-code", "codex-cli"]
    path: str
    foreign_session_id: str | None


def find_import(conn: sqlite3.Connection, origin: ForeignOrigin) -> SessionId | None:
    """Use main's origin, including its path fallback for logs without an id."""
    field, key = (("foreign_session_id", origin.foreign_session_id) if origin.foreign_session_id
                  else ("path", origin.path))
    row = conn.execute(
        "SELECT id FROM sessions WHERE source = ? AND json_valid(origin_json)"
        " AND json_extract(origin_json, '$.imported_from.tool') = ?"
        " AND json_extract(origin_json, ?) = ? ORDER BY started_at LIMIT 1",
        (origin.tool, origin.tool, f"$.imported_from.{field}", key)).fetchone()
    return SessionId(row[0]) if row else None


@dataclass(frozen=True, slots=True)
class Imported:
    session: SessionId
    created: bool


def import_history(db: Database, *, messages: tuple[MessageRecord, ...], profile: str, title: str,
                   cwd: str | None, origin: ForeignOrigin | None) -> Imported:
    """Desktop reopens its first copy. A CLI import makes a new writable cli chat each time."""
    if not messages:
        raise ValueError("There are no messages to import")
    sid = new_session_id(hex_digits=12 if origin else 6)
    source = origin.tool if origin else "cli"
    provenance = json.dumps({"imported_from": asdict(origin)}) if origin else None

    def write(conn: sqlite3.Connection) -> Imported:
        if origin and (existing := find_import(conn, origin)):
            return Imported(existing, False)
        taken = conn.execute("SELECT 1 FROM sessions WHERE title = ?", (title,)).fetchone()
        chosen = title if not taken else f"{title} ({sid[-12:]})" if origin else None
        conn.execute(
            "INSERT INTO sessions (id, source, created_source, title, started_at, cwd, profile_name, origin_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, source, source, chosen, messages[0].timestamp, cwd, profile, provenance))
        for row in messages:
            insert_message(conn, sid, row, None)
        return Imported(sid, True)

    return db.write(write)
