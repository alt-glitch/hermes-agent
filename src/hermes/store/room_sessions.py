"""A group's private conversation in each responding member's own profile.

The original gateway looked up a hidden session by exact title and source.
The first rewrite used a stable id but left some group turns in ordinary chat
history. Keep the id and its receipts when adopting one of those sessions.
"""

import hashlib
import sqlite3
from dataclasses import dataclass

from hermes.core.clock import Instant
from hermes.core.ids import SessionId
from hermes.store import lineage
from hermes.store.db import Database
from hermes.store.rooms import Group, InstallId, MemberId, Refused, RoomId, compact
from hermes.store.sessions import RETIRED_PREFIX


def member_session(db: Database, group: Group, *, host: str, profile: str) -> SessionId:
    """Reserve before model execution, so no private turn is ever visible between writes."""
    title = f"Group: {group.room_id}"
    scope = (host, group.room_id, group.epoch, profile)
    key = SessionId("group-" + hashlib.sha256(compact(scope).encode()).hexdigest()[:40])

    def ensure(conn: sqlite3.Connection) -> SessionId:
        rows = conn.execute("SELECT id, source, title, hidden FROM sessions WHERE id=? OR title=?",
                            (key, title)).fetchall()
        if len(rows) > 1:
            raise Refused("Another chat already holds this group title.")
        if not rows:
            if conn.execute("SELECT 1 FROM state_meta WHERE key=?", (RETIRED_PREFIX + key,)).fetchone():
                raise Refused("This group session was deleted.")
            conn.execute("INSERT INTO sessions (id,source,created_source,title,title_source,hidden,started_at)"
                         " VALUES (?, 'bot_room', 'bot_room', ?, 'user', 1, ?)",
                         (key, title, Instant.now().epoch_seconds))
            return key
        current, source, label, hidden = rows[0]
        if source == "bot_room" and hidden and label == title:
            # A rewrite reservation names its host and epoch. Only the original
            # gateway's unrelated session ids can be resolved by title alone.
            if current.startswith("group-") and current != key:
                raise Refused("This group belongs to a different host or epoch.")
            root = lineage.root_of(conn, SessionId(current))
            if root is not None and conn.execute(
                "SELECT 1 FROM sessions WHERE id=? AND source='bot_room' AND hidden=1", (root,)
            ).fetchone():
                return root
        if current == key and source == "group_chat":
            if lineage.root_of(conn, key) != key:
                raise Refused("The member session belongs to another conversation.")
            for part in lineage.members(conn, key):
                changed = conn.execute("UPDATE sessions SET hidden=1, source='bot_room'"
                                       " WHERE id=? AND source='group_chat'", (part,))
                if not changed.rowcount:
                    raise Refused("The member session includes an unrelated chat.")
            conn.execute("UPDATE sessions SET title=?, title_source='user' WHERE id=?", (title, key))
            return key
        raise Refused("A different chat already uses this group session or title.")

    return db.write(ensure)


@dataclass(frozen=True, slots=True, kw_only=True)
class HostedSeat:
    """A seat this profile holds in a group another install hosts: that install, the room, the member it is there."""

    home_install_id: InstallId
    room_id: RoomId
    member_id: MemberId
    profile: str


def remote_member_session(db: Database, seat: HostedSeat) -> SessionId:
    """The hidden conversation a group hosted on another install runs this profile's turns in (main's hosted member
    session, `api_server_room_dispatch._ensure_hosted_member_session`): one per room seat, titled as the room's local
    sessions are. One the user deleted stays deleted: the seat's next turn opens the next generation."""
    title = f"Group: {seat.room_id}"
    seed = f"{seat.home_install_id}\0{seat.room_id}\0{seat.member_id}\0{seat.profile}"

    def ensure(conn: sqlite3.Connection) -> SessionId:
        generation = 1
        while True:
            key = SessionId("room_" + hashlib.sha256(
                (seed if generation == 1 else f"{seed}\0{generation}").encode()).hexdigest()[:32])
            if not conn.execute("SELECT 1 FROM state_meta WHERE key=?", (RETIRED_PREFIX + key,)).fetchone():
                break
            generation += 1
        row = conn.execute("SELECT source, title FROM sessions WHERE id=?", (key,)).fetchone()
        if row is not None:
            if tuple(row) != ("bot_room", title):
                raise Refused("A different chat already uses this group session.")
            return key
        if conn.execute("SELECT 1 FROM sessions WHERE title=? AND id<>?", (title, key)).fetchone():
            raise Refused("Another chat already holds this group title.")
        conn.execute("INSERT INTO sessions (id,source,created_source,title,title_source,hidden,started_at)"
                     " VALUES (?, 'bot_room', 'bot_room', ?, 'user', 1, ?)", (key, title, Instant.now().epoch_seconds))
        return key

    return db.write(ensure)
