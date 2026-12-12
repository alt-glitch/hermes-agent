"""Gateway-owned Bot Mode rooms in the hosting profile's state.db.

Ownership is independent of the current authority. Never claim an existing room by
supplying its id. Each append checks both fences and advances its cursor in one write.
"""

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, NewType

if TYPE_CHECKING:
    from hermes.store.db import Database

RoomId = NewType("RoomId", str)
OWNER_PREFIX = "gateway.hosted.owner.v1:"
MAX_TEXT_BYTES = 64 * 1024
MAX_EVENTS_PER_ROOM = 50_000
MAX_ROOM_EVENT_BYTES = 256 * 1024 * 1024
MAX_GATEWAY_EVENT_BYTES = 16 * 1024 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


class Refused(Exception):
    """A room action cannot be completed. Safe to show to the caller."""


@dataclass(frozen=True, slots=True)
class GroupMember:
    profile: str
    handle: str
    display_name: str


@dataclass(frozen=True, slots=True)
class Group:
    room_id: RoomId
    name: str
    members: tuple[GroupMember, ...]
    revision: int
    epoch: int
    latest: int
    local: bool


@dataclass(frozen=True, slots=True)
class GroupEvent:
    seq: int
    event_id: str
    kind: str
    author: str
    label: str
    text: str
    created_at: float
    discussion: str


def compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _name(raw: str) -> str:
    name = raw.strip()
    if not name or len(name) > 200:
        raise Refused("Choose a group name between 1 and 200 characters.")
    return name


def roster(members: tuple[GroupMember, ...]) -> str:
    if not 2 <= len(members) <= 6:
        raise Refused("Choose two to six agents.")
    handles = {"all", "everyone"}
    profiles: set[str] = set()
    seats = []
    for member in members:
        if not _IDENTIFIER.fullmatch(member.handle) or not _IDENTIFIER.fullmatch(member.profile):
            raise Refused("Invalid agent profile or handle.")
        if member.handle.casefold() in handles:
            raise Refused("Choose distinct handles. @all and @everyone are reserved.")
        if member.profile.casefold() in profiles:
            raise Refused("Choose distinct profiles.")
        if len(member.display_name) > 200:
            raise Refused("An agent name is too long.")
        profiles.add(member.profile.casefold())
        handles.add(member.handle.casefold())
        seats.append({"member_id": member.profile, "profile": member.profile, "handle": member.handle,
                      "display_name": member.display_name.strip(),
                      "target": {"kind": "local", "profile": member.profile}})
    return compact(seats)


def _rows(conn: sqlite3.Connection) -> sqlite3.Cursor:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor


def _group(row: sqlite3.Row) -> Group:
    seats = json.loads(row["members_json"])
    members = tuple(GroupMember(seat["profile"], seat["handle"], seat.get("display_name", "")) for seat in seats)
    local = all(seat["profile"] == seat.get("member_id") and (not seat.get("target") or seat["target"] == {
        "kind": "local", "profile": seat["profile"]}) for seat in seats)
    return Group(RoomId(row["room_id"]), row["name"], members, row["revision"], row["authority_epoch"],
                 row["next_seq"] - 1, local)


def _event(row: sqlite3.Row) -> GroupEvent:
    actor = json.loads(row["actor_json"])
    payload = json.loads(row["payload_json"])
    return GroupEvent(row["seq"], row["event_id"], row["kind"], actor["id"], actor.get("display_name") or actor["id"],
                      payload.get("text", ""), row["created_at"], payload.get("discussion_event_id", row["event_id"]))


def append(conn: sqlite3.Connection, room: RoomId, authority: str | None, event_id: str, kind: str,
           actor: str, payload: str, now: float, *, replay_first: bool = False) -> tuple[int, bool]:
    existing = conn.execute("SELECT seq, kind, actor_json, payload_json FROM hosted_room_events"
                            " WHERE room_id = ? AND event_id = ?", (room, event_id)).fetchone()
    if existing is not None:
        if not replay_first and tuple(existing)[1:] != (kind, actor, payload):
            raise Refused("This message identifier was already used for different content.")
        return int(existing[0]), True
    seq, epoch, used = _owned_room(conn, room, authority)
    size = len((event_id + kind + actor + payload).encode("utf-8"))
    if seq - 1 >= MAX_EVENTS_PER_ROOM:
        raise Refused("This Group Chat reached its history limit. Start a new Group Chat to continue.")
    total = int(conn.execute("SELECT COALESCE(SUM(event_bytes), 0) FROM hosted_rooms").fetchone()[0])
    if used + size > MAX_ROOM_EVENT_BYTES or total + size > MAX_GATEWAY_EVENT_BYTES:
        raise Refused("This Group Chat reached its storage limit. Start a new Group Chat to continue.")
    conn.execute("INSERT INTO hosted_room_events (room_id, seq, event_id, kind, actor_json, authority_epoch,"
                 " payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (room, seq, event_id, kind, actor, epoch, payload, now))
    conn.execute("UPDATE hosted_rooms SET next_seq = ?, event_bytes = event_bytes + ?, updated_at = ?"
                 " WHERE room_id = ?", (seq + 1, size, now, room))
    return seq, False


def _owned_room(conn: sqlite3.Connection, room: RoomId, authority: str | None) -> tuple[int, int, int]:
    """(next seq, authority epoch, event bytes) of a live room this install's gateway owns here."""
    owned = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'state_meta'").fetchone() and conn.execute(
        "SELECT 1 FROM state_meta WHERE key = ?", (OWNER_PREFIX + room,)).fetchone()
    row = conn.execute("SELECT next_seq, authority_epoch, event_bytes, authority_gateway_id FROM hosted_rooms"
                       " WHERE room_id = ? AND disbanded_at IS NULL", (room,)).fetchone()
    if not owned or row is None:
        raise Refused("no live Group Chat with that id on this machine")
    if authority is None or row[3] != authority:
        raise Refused("This Group Chat is managed by another gateway.")
    return int(row[0]), int(row[1]), int(row[2])


class RoomBook:
    def __init__(self, db: Database, owner: str, authority: str) -> None:
        self.db = db
        self.owner = owner
        self.authority = authority

    def _read(self, conn: sqlite3.Connection, room: RoomId) -> sqlite3.Row:
        row = _rows(conn).execute("SELECT r.* FROM hosted_rooms r JOIN state_meta m ON m.key = ? || r.room_id"
                           " WHERE r.room_id = ? AND r.disbanded_at IS NULL AND r.authority_gateway_id = ?"
                           " AND m.value = ?", (OWNER_PREFIX, room, self.authority, self.owner)).fetchone()
        if row is None:
            raise Refused("This group is unavailable on this gateway.")
        return row

    def groups(self) -> tuple[Group, ...]:
        def read(conn: sqlite3.Connection) -> tuple[Group, ...]:
            rows = _rows(conn).execute("SELECT r.* FROM hosted_rooms r JOIN state_meta m ON m.key = ? || r.room_id"
                                " WHERE r.disbanded_at IS NULL AND r.authority_gateway_id = ? AND m.value = ?"
                                " ORDER BY r.updated_at DESC, r.room_id", (OWNER_PREFIX, self.authority, self.owner))
            return tuple(_group(row) for row in rows)
        return self.db.read(read)

    def create(self, room: RoomId, name: str, members: tuple[GroupMember, ...]) -> Group:
        if not _IDENTIFIER.fullmatch(room):
            raise Refused("Invalid group identifier.")
        label = _name(name)
        seats = roster(members)

        def write(conn: sqlite3.Connection) -> Group:
            if conn.execute("SELECT 1 FROM hosted_rooms WHERE room_id = ?", (room,)).fetchone():
                previous = self._read(conn, room)
                if previous["name"] != label or compact(json.loads(previous["members_json"])) != seats:
                    raise Refused("A different group already uses this identifier.")
                return _group(previous)
            if conn.execute("SELECT 1 FROM hosted_room_retired_ids WHERE room_id = ?", (room,)).fetchone():
                raise Refused("This group was disbanded.")
            now = time.time()
            claim = conn.execute("INSERT OR IGNORE INTO state_meta (key, value) VALUES (?, ?)",
                                 (OWNER_PREFIX + room, self.owner))
            if not claim.rowcount:
                raise Refused("This group identifier is reserved.")
            conn.execute("INSERT INTO hosted_rooms (room_id, name, members_json, authority_gateway_id,"
                         " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                         (room, label, seats, self.authority, now, now))
            return _group(self._read(conn, room))
        return self.db.write(write)

    def rename(self, room: RoomId, revision: int, name: str) -> Group:
        def write(conn: sqlite3.Connection) -> Group:
            before = self._read(conn, room)
            if before["revision"] != revision:
                raise Refused("The group was edited elsewhere. Refresh it before renaming.")
            conn.execute("UPDATE hosted_rooms SET name = ?, revision = revision + 1, updated_at = ? WHERE room_id = ?",
                         (_name(name), time.time(), room))
            return _group(self._read(conn, room))
        return self.db.write(write)

    def history(self, room: RoomId, after: int, epoch: int) -> tuple[Group, tuple[GroupEvent, ...]]:
        def read(conn: sqlite3.Connection) -> tuple[Group, tuple[GroupEvent, ...]]:
            group = _group(self._read(conn, room))
            cursor = after if epoch == group.epoch else 0
            rows = _rows(conn).execute("SELECT * FROM hosted_room_events WHERE room_id = ? AND seq > ? AND seq <= ?"
                                " ORDER BY seq LIMIT 100", (room, cursor, group.latest))
            return group, tuple(_event(row) for row in rows)
        return self.db.read(read)
