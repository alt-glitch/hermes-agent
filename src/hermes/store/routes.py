"""The messaging route table: which conversation a chat's session key leads to now.

`gateway_routing(scope, session_key, entry_json, updated_at)` is the table `main` kept its routes
in (`scope` is the absolute `<home>/sessions` path of the profile whose chats they are), so an
upgraded gateway keeps every chat in its conversation. `entry_json` is `main`'s SessionEntry
document; readers need its `session_id` and its `origin` (the chat that made the route, which
tells two chats with one key apart, `hermes.gateway.inbound.routing`), writers keep the rest of `main`'s
fields so a route written here still opens in `main`.

`stamp` fills the peer columns of a gateway session's `sessions` row (`main` re-stamped them each
turn), which `hermes sessions list` and the desktop show.
"""

import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hermes.store import lineage
from hermes.store.db import Database


@dataclass(frozen=True, slots=True)
class Peer:
    """The chat a gateway session belongs to, as its `sessions` row records it."""

    source: str
    session_key: str
    chat_id: str | None
    chat_type: str | None
    thread_id: str | None
    user_id: str | None
    display_name: str | None
    origin_json: str


class Routes:
    """The route table in *db*; the `sessions` rows it points at in *sessions* (the same file
    unless one gateway serves several profiles, whose routes live in the launch profile's)."""

    def __init__(self, db: Database, *, sessions: Database | None = None) -> None:
        self.db = db
        self.sessions = sessions or db

    def get(self, scope: str, key: str) -> dict[str, Any] | None:
        def query(conn: sqlite3.Connection) -> Any:
            return conn.execute("SELECT entry_json FROM gateway_routing WHERE scope = ? AND session_key = ?",
                                (scope, key)).fetchone()

        row = self.db.read(query)
        if row is None:
            return None
        try:
            entry = json.loads(row[0])
        except ValueError:
            return None
        return entry if isinstance(entry, dict) and isinstance(entry.get("session_id"), str) else None

    def scope(self, scope: str) -> dict[str, dict[str, Any]]:
        """Every route of *scope*, by session key (the legacy `sessions.json` mirror is this map)."""
        rows = self.db.read(lambda conn: conn.execute(
            "SELECT session_key, entry_json FROM gateway_routing WHERE scope = ? ORDER BY rowid", (scope,)).fetchall())
        found: dict[str, dict[str, Any]] = {}
        for key, text in rows:
            try:
                entry = json.loads(text)
            except ValueError:
                continue
            if isinstance(entry, dict):
                found[key] = entry
        return found

    def put(self, scope: str, key: str, entry: Mapping[str, Any], at: float) -> None:
        text = json.dumps(dict(entry))
        self.db.write(lambda conn: conn.execute(
            "INSERT INTO gateway_routing (scope, session_key, entry_json, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (scope, session_key) DO UPDATE SET entry_json = excluded.entry_json,"
            " updated_at = excluded.updated_at", (scope, key, text, at)))

    def move(self, scope: str, old: str, new: str, entry: Mapping[str, Any], at: float) -> bool:
        """Re-key the route under *old* as *new* with *entry*, in one transaction; False when *old*
        is gone or *new* is taken (another writer won)."""
        text = json.dumps(dict(entry))

        def change(conn: sqlite3.Connection) -> bool:
            if conn.execute("SELECT 1 FROM gateway_routing WHERE scope = ? AND session_key = ?",
                            (scope, new)).fetchone():
                return False
            gone = conn.execute("DELETE FROM gateway_routing WHERE scope = ? AND session_key = ?", (scope, old))
            if gone.rowcount != 1:
                return False
            conn.execute("INSERT INTO gateway_routing (scope, session_key, entry_json, updated_at) VALUES (?, ?, ?, ?)",
                         (scope, new, text, at))
            return True

        return self.db.write(change)

    def is_open(self, session_id: str) -> bool | None:
        """Whether the session exists and has not ended (None: not stored yet, as a route made before its
        conversation's first turn). A deleted session is not open: its route is spent, and the chat's next
        message starts a new conversation (`main` drops a deleted session's routes, #42422)."""
        from hermes.store.sessions import RETIRED_PREFIX

        def query(conn: sqlite3.Connection) -> bool | None:
            row = conn.execute("SELECT ended_at FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row is not None:
                return row[0] is None
            deleted = conn.execute("SELECT 1 FROM state_meta WHERE key = ?", (RETIRED_PREFIX + session_id,)).fetchone()
            return False if deleted else None

        return self.sessions.read(query)

    def origin(self, session_id: str) -> dict[str, Any] | None:
        """The recorded gateway source of the invoking conversation, scoped to this profile's state."""

        def query(conn: sqlite3.Connection) -> dict[str, Any] | None:
            row = conn.execute("SELECT origin_json FROM sessions WHERE id=? AND chat_id IS NOT NULL",
                               (session_id,)).fetchone()
            try:
                data = json.loads(row[0]) if row and row[0] else None
            except (ValueError, TypeError):
                return None
            return data if isinstance(data, dict) else None

        return self.sessions.read(query)

    def chats(self, platform: str) -> list[tuple[dict[str, Any], str]]:
        """The chats *platform*'s conversations were with, most recently active first: (origin, chat type) of the
        newest conversation under each session key (`main`'s `list_gateway_sessions(active_only=False)`, what its
        channel directory is built from). A row without an origin document gives its peer columns."""
        def query(conn: sqlite3.Connection) -> list[Any]:
            return conn.execute(
                "SELECT s.origin_json, s.chat_id, s.thread_id, s.display_name, s.chat_type FROM sessions s"
                " WHERE s.session_key IS NOT NULL AND LOWER(s.source) = LOWER(?) AND s.started_at = ("
                " SELECT MAX(s2.started_at) FROM sessions s2 WHERE s2.session_key = s.session_key)"
                f" ORDER BY {lineage.freshest('s')} DESC, s.started_at DESC, s.id DESC", (platform,)).fetchall()

        found: list[tuple[dict[str, Any], str]] = []
        for origin_json, chat_id, thread_id, name, chat_type in self.sessions.read(query):
            try:
                origin = json.loads(origin_json) if origin_json else None
            except ValueError:
                origin = None
            if not isinstance(origin, dict) or not origin:
                origin = {"chat_id": chat_id, "thread_id": thread_id, "chat_name": name}
            found.append((origin, chat_type or "dm"))
        return found

    def stamp(self, session_id: str, peer: Peer) -> bool:
        def change(conn: sqlite3.Connection) -> bool:
            cursor = conn.execute(
                "UPDATE sessions SET session_key = ?, chat_id = ?, chat_type = ?, thread_id = ?, user_id = ?,"
                " display_name = ?, origin_json = ?, created_source = COALESCE(created_source, ?) WHERE id = ?",
                (peer.session_key, peer.chat_id, peer.chat_type, peer.thread_id, peer.user_id, peer.display_name,
                 peer.origin_json, peer.source, session_id))
            return cursor.rowcount == 1

        return self.sessions.write(change)

    def end(self, session_id: str, reason: str, at: float) -> None:
        self.sessions.write(lambda conn: conn.execute(
            "UPDATE sessions SET ended_at = ?, end_reason = ? WHERE id = ? AND ended_at IS NULL",
            (at, reason, session_id)))
