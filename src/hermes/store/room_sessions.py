"""A group's private conversation in each responding member's own profile.

The original gateway looked up a hidden session by exact title and source.
The first rewrite used a stable id but left some group turns in ordinary chat
history. Keep the id and its receipts when adopting one of those sessions.
"""

import hashlib
import sqlite3

from hermes.core.clock import Instant
from hermes.core.ids import SessionId
from hermes.store import lineage
from hermes.store.db import Database
from hermes.store.rooms import Group, Refused, compact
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
