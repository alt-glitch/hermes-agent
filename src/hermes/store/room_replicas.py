"""A copy of a group's log kept by a gateway that does not host it, and the fenced takeover of the group (main's
gateway/hosted_room_replicas.py over persistence/sqlite/gateway/hosted_room_replicas.py, main's tables in the
hosting profile's state.db, created on first use as main creates them).

- `page` reads the hosting gateway's log after a sequence number, verbatim, stamped with its authority.
- `ingest` stores a page's unseen events in order: idempotent; a sequence gap or an older authority epoch is
  refused; a retried or late page never rewinds the stored name, roster or latest sequence (main 5802a9b454).
- `promote` continues the group HERE at the next epoch, with a lineage-proving `authority.claimed` event, so wherever
  that event is replicated the old epoch is stale. The caller decides when takeover is safe (the user confirms).
- `demote` fences this gateway's stale authority once a newer epoch is proven: `authority.lost`, and the observed
  lineage adopted, so nothing can commit here at the old epoch. Idempotent per lineage.
"""

import json
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.core.units import EpochSeconds

if TYPE_CHECKING:
    from hermes.store.rooms import RoomId

MAX_REPLICA_ROOMS = 256
MAX_REPLICA_EVENT_BYTES = 256 * 1024 * 1024
MAX_PAGE = 500
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS hosted_room_replicas (
            room_id TEXT PRIMARY KEY, name TEXT NOT NULL, members_json TEXT NOT NULL,
            authority_gateway_id TEXT NOT NULL,
            authority_epoch INTEGER NOT NULL CHECK (authority_epoch >= 1),
            last_seq INTEGER NOT NULL DEFAULT 0 CHECK (last_seq >= 0),
            latest_seq INTEGER NOT NULL DEFAULT 0, event_bytes INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL, updated_at REAL NOT NULL
        )""",
    """CREATE TABLE IF NOT EXISTS hosted_room_replica_events (
            room_id TEXT NOT NULL, seq INTEGER NOT NULL CHECK (seq >= 1), event_id TEXT NOT NULL,
            kind TEXT NOT NULL, actor_json TEXT NOT NULL, authority_epoch INTEGER,
            payload_json TEXT NOT NULL, created_at REAL NOT NULL,
            PRIMARY KEY (room_id, seq)
        )""")
_COLUMNS = "(room_id, seq, event_id, kind, actor_json, authority_epoch, payload_json, created_at)"
_CONTROL_ACTOR = '{"id":"authority-control","kind":"system"}'


class ReplicaRefused(Exception):
    """A replica write that cannot apply (main's ReplicaError family); safe to show."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Authority:
    """Who hosts a group and at which epoch: the lineage a takeover is fenced by."""

    gateway_id: str
    epoch: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplicaEvent:
    """One log event as the hosting gateway stored it: actor and payload are its canonical JSON, verbatim."""

    seq: int
    event_id: str
    kind: str
    actor_json: str
    authority_epoch: int | None
    payload_json: str
    created_at: float


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplicaPage:
    """A page of the hosting gateway's log after a sequence, with the group's name and roster then and the authority
    that wrote it (main's `read_events` page: `authority`, `latest_seq`, `events`)."""

    room_id: str
    name: str
    members_json: str
    authority_gateway_id: str
    authority_epoch: int
    latest_seq: int
    events: tuple[ReplicaEvent, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Ingested:
    room_id: str
    stored_seq: int
    ingested: int
    authority_gateway_id: str
    authority_epoch: int
    caught_up: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class ReplicaState:
    room_id: str
    name: str
    members_json: str
    authority_gateway_id: str
    authority_epoch: int
    last_seq: int
    latest_seq: int
    event_bytes: int
    created_at: float
    updated_at: float


@dataclass(frozen=True, slots=True, kw_only=True)
class Promoted:
    room_id: str
    authority_gateway_id: str
    authority_epoch: int
    previous_gateway_id: str
    previous_epoch: int
    claim_seq: int


@dataclass(frozen=True, slots=True, kw_only=True)
class Demoted:
    room_id: str
    authority_gateway_id: str
    authority_epoch: int
    idempotent: bool


def _schema(conn: sqlite3.Connection) -> None:
    for statement in _SCHEMA:
        conn.execute(statement)


def _json(text: str, what: str) -> str:
    """The canonical form of a JSON object (sorted keys, no spaces, UTF-8 kept), as main stores actor and payload."""
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        raise ReplicaRefused("invalid_page", f"event.{what} must be a JSON object") from None
    if not isinstance(value, dict):
        raise ReplicaRefused("invalid_page", f"event.{what} must be a JSON object")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _size(event: ReplicaEvent) -> int:
    """main's `_event_bytes`: id, kind and the actor and payload as compact JSON, in UTF-8."""
    return len("".join((event.event_id, event.kind, event.actor_json, event.payload_json)).encode("utf-8"))


def page(conn: sqlite3.Connection, room: RoomId, after: int, limit: int = 100) -> ReplicaPage | None:
    """The hosting side's log after *after*, oldest first, at most *limit* events (None: no live group here)."""
    row = conn.execute("SELECT name, members_json, authority_gateway_id, authority_epoch, next_seq FROM hosted_rooms"
                       " WHERE room_id=? AND disbanded_at IS NULL", (room,)).fetchone()
    if row is None:
        return None
    rows = conn.execute("SELECT seq, event_id, kind, actor_json, authority_epoch, payload_json, created_at"
                        " FROM hosted_room_events WHERE room_id=? AND seq>? ORDER BY seq LIMIT ?",
                        (room, max(0, after), max(1, min(limit, MAX_PAGE)))).fetchall()
    return ReplicaPage(room_id=room, name=row[0], members_json=row[1], authority_gateway_id=row[2],
                       authority_epoch=int(row[3]), latest_seq=int(row[4]) - 1,
                       events=tuple(ReplicaEvent(seq=int(r[0]), event_id=r[1], kind=r[2], actor_json=r[3],
                                                 authority_epoch=None if r[4] is None else int(r[4]),
                                                 payload_json=r[5], created_at=float(r[6])) for r in rows))


def ingest(conn: sqlite3.Connection, replica: ReplicaPage, now: EpochSeconds) -> Ingested:
    """Store a page's unseen events in order (main `ingest_page`). Refuses an older authority epoch than the stored
    one, a page that skips sequences, and events past the replica byte budget."""
    if replica.authority_epoch < 1 or not replica.authority_gateway_id:
        raise ReplicaRefused("invalid_page", "page.authority is required for replication")
    previous = None
    for event in replica.events:
        if event.seq < 1 or (previous is not None and event.seq != previous + 1):
            raise ReplicaRefused("replica_gap", "page events must be contiguous")
        if not event.event_id or not event.kind:
            raise ReplicaRefused("invalid_page", "event.event_id and event.kind must be non-empty")
        previous = event.seq
    events = tuple(ReplicaEvent(seq=e.seq, event_id=e.event_id, kind=e.kind, actor_json=_json(e.actor_json, "actor"),
                                authority_epoch=e.authority_epoch, payload_json=_json(e.payload_json, "payload"),
                                created_at=e.created_at or now) for e in replica.events)
    _schema(conn)
    row = conn.execute("SELECT authority_epoch, last_seq, latest_seq, event_bytes FROM hosted_room_replicas"
                       " WHERE room_id=?", (replica.room_id,)).fetchone()
    if row is None and int(conn.execute("SELECT COUNT(*) FROM hosted_room_replicas").fetchone()[0]) \
            >= MAX_REPLICA_ROOMS:
        raise ReplicaRefused("replica_full", "replica room capacity exhausted")
    stored_epoch, last_seq, stored_latest, stored_bytes = (0, 0, 0, 0) if row is None else map(int, row)
    if replica.authority_epoch < stored_epoch:
        raise ReplicaRefused("replica_epoch_regression", "page authority epoch is older than the stored replica epoch")
    fresh = [e for e in events if e.seq > last_seq]
    if fresh and fresh[0].seq != last_seq + 1:
        raise ReplicaRefused("replica_gap", "page skips sequences the replica has not stored")
    added = 0
    for event in fresh:
        added += _size(event)
        if stored_bytes + added > MAX_REPLICA_EVENT_BYTES:
            raise ReplicaRefused("replica_full", "replica event storage exhausted")
        conn.execute(f"INSERT INTO hosted_room_replica_events {_COLUMNS} VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (replica.room_id, event.seq, event.event_id, event.kind, event.actor_json,
                      event.authority_epoch, event.payload_json, event.created_at))
    new_last = fresh[-1].seq if fresh else last_seq
    page_latest = max(replica.latest_seq, new_last)
    authority = (replica.authority_gateway_id, replica.authority_epoch)
    if row is None:
        conn.execute("INSERT INTO hosted_room_replicas (room_id, name, members_json, authority_gateway_id,"
                     " authority_epoch, last_seq, latest_seq, event_bytes, created_at, updated_at)"
                     " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (replica.room_id, replica.name, replica.members_json, *authority, new_last, page_latest, added,
                      now, now))
        latest = page_latest
    else:
        latest = stored_latest
        # The name and roster are a snapshot at the page's (epoch, latest seq): a page no newer keeps the stored ones.
        if (replica.authority_epoch, page_latest) > (stored_epoch, stored_latest):
            conn.execute("UPDATE hosted_room_replicas SET name=?, members_json=?, latest_seq=? WHERE room_id=?",
                         (replica.name, replica.members_json, page_latest, replica.room_id))
            latest = page_latest
        latest = max(latest, new_last)
        conn.execute("UPDATE hosted_room_replicas SET authority_gateway_id=?, authority_epoch=?, last_seq=?,"
                     " latest_seq=?, event_bytes=event_bytes+?, updated_at=? WHERE room_id=?",
                     (*authority, new_last, latest, added, now, replica.room_id))
    return Ingested(room_id=replica.room_id, stored_seq=new_last, ingested=len(fresh),
                    authority_gateway_id=authority[0], authority_epoch=authority[1], caught_up=new_last >= latest)


def state(conn: sqlite3.Connection, room: RoomId) -> ReplicaState | None:
    _schema(conn)
    row = conn.execute("SELECT room_id, name, members_json, authority_gateway_id, authority_epoch, last_seq,"
                       " latest_seq, event_bytes, created_at, updated_at FROM hosted_room_replicas WHERE room_id=?",
                       (room,)).fetchone()
    if row is None:
        return None
    return ReplicaState(room_id=row[0], name=row[1], members_json=row[2], authority_gateway_id=row[3],
                        authority_epoch=int(row[4]), last_seq=int(row[5]), latest_seq=int(row[6]),
                        event_bytes=int(row[7]), created_at=float(row[8]), updated_at=float(row[9]))


def _control(kind: str, lineage: Authority, previous: str, extra: dict[str, object]) -> tuple[str, str, str, str]:
    """main's `_control_event`: the system `authority.<kind>` event of the new lineage."""
    body = json.dumps({"previous_gateway_id": previous, "authority_gateway_id": lineage.gateway_id,
                       "authority_epoch": lineage.epoch, **extra}, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return f"system:authority-{kind}:{lineage.epoch}", f"authority.{kind}", _CONTROL_ACTOR, body


def promote(conn: sqlite3.Connection, room: RoomId, *, local: str, owner_key: str, owner: str, reason: str,
            now: EpochSeconds) -> Promoted:
    """Make the replica a group hosted here at the next epoch (main `promote_replica`): its log copied verbatim, then
    `authority.claimed` naming the previous authority. *owner_key*/*owner*: this gateway's owner claim on the group
    (the rewrite reads a group only with its owner key)."""
    if not reason or len(reason) > 200:
        raise ReplicaRefused("invalid_params", "reason must be a non-empty string of at most 200 chars")
    _schema(conn)
    replica = state(conn, room)
    if replica is None:
        raise ReplicaRefused("replica_not_found", "replica not found")
    if replica.authority_gateway_id == local:
        raise ReplicaRefused("already_authority", "this gateway already holds the room authority")
    if conn.execute("SELECT 1 FROM hosted_rooms WHERE room_id=?", (room,)).fetchone():
        raise ReplicaRefused("room_conflict", "room_id already exists in the local authoritative store")
    if conn.execute("SELECT 1 FROM hosted_room_retired_ids WHERE room_id=?", (room,)).fetchone():
        raise ReplicaRefused("room_conflict", "room_id belongs to a disbanded room")
    epoch, claim_seq = replica.authority_epoch + 1, replica.last_seq + 1
    claim = _control("claimed", Authority(local, epoch), replica.authority_gateway_id,
                     {"promoted_from_replica": True, "reason": reason})
    size = len("".join(claim).encode("utf-8"))
    conn.execute("INSERT INTO hosted_rooms (room_id, name, members_json, authority_gateway_id, authority_epoch,"
                 " next_seq, event_bytes, revision, created_at, updated_at, disbanded_at)"
                 " VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, NULL)",
                 (room, replica.name, replica.members_json, local, epoch, claim_seq + 1, replica.event_bytes + size,
                  now, now))
    conn.execute(f"INSERT INTO hosted_room_events {_COLUMNS} SELECT room_id, seq, event_id, kind, actor_json,"
                 " authority_epoch, payload_json, created_at FROM hosted_room_replica_events WHERE room_id=?", (room,))
    conn.execute(f"INSERT INTO hosted_room_events {_COLUMNS} VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (room, claim_seq, *claim[:2], claim[2], epoch, claim[3], now))
    conn.execute("DELETE FROM hosted_room_replica_events WHERE room_id=?", (room,))
    conn.execute("DELETE FROM hosted_room_replicas WHERE room_id=?", (room,))
    # Never claim a group by its id: an owner key another owner holds refuses the promotion.
    claimed = conn.execute("INSERT OR IGNORE INTO state_meta (key, value) VALUES (?, ?)", (owner_key, owner))
    if not claimed.rowcount and conn.execute("SELECT value FROM state_meta WHERE key=?",
                                             (owner_key,)).fetchone()[0] != owner:
        raise ReplicaRefused("room_conflict", "this group identifier is reserved by another owner")
    return Promoted(room_id=room, authority_gateway_id=local, authority_epoch=epoch,
                    previous_gateway_id=replica.authority_gateway_id, previous_epoch=replica.authority_epoch,
                    claim_seq=claim_seq)


def demote(conn: sqlite3.Connection, room: RoomId, *, observed: Authority, local: str, now: EpochSeconds) -> Demoted:
    """Hand the group to a proven newer authority (main `demote_room`): `authority.lost` at the observed epoch."""
    if observed.epoch < 1 or not observed.gateway_id:
        raise ReplicaRefused("invalid_params", "observed_epoch must be a positive integer")
    row = conn.execute("SELECT authority_gateway_id, authority_epoch, next_seq FROM hosted_rooms"
                       " WHERE room_id=? AND disbanded_at IS NULL", (room,)).fetchone()
    if row is None:
        raise ReplicaRefused("room_not_found", "room not found in the local authoritative store")
    current, epoch = str(row[0]), int(row[1])
    if Authority(current, epoch) == observed:
        return Demoted(room_id=room, authority_gateway_id=current, authority_epoch=epoch, idempotent=True)
    if observed.epoch <= epoch:
        raise ReplicaRefused("replica_epoch_regression", "observed epoch does not supersede the stored authority")
    if current != local:
        raise ReplicaRefused("not_authority", "room is not locally authoritative; nothing to demote")
    lost = _control("lost", observed, current, {})
    conn.execute(f"INSERT INTO hosted_room_events {_COLUMNS} VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (room, int(row[2]), *lost[:2], lost[2], observed.epoch, lost[3], now))
    conn.execute("UPDATE hosted_rooms SET authority_gateway_id=?, authority_epoch=?, next_seq=next_seq+1,"
                 " revision=revision+1, updated_at=? WHERE room_id=?", (observed.gateway_id, observed.epoch, now, room))
    return Demoted(room_id=room, authority_gateway_id=observed.gateway_id, authority_epoch=observed.epoch,
                   idempotent=False)
