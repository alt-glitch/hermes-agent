"""One cron result posted into a group chat (`deliver: room:<id>[@<profile>]`), as `main`'s
`cron/scheduler_delivery_room.py` posts it: one `message.user` event in the room's log, labelled with
the job's name, written once per (room, job, execution, notice) whatever retries it.

A room lives in the `state.db` of the profile hosting it. A post goes only into a room this
installation's gateway owns (its owner key is in that store and its authority is this install's
id); the room's driver, which wakes the members a post @mentions, is not here.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NewType

if TYPE_CHECKING:
    from hermes.store.db import Database

RoomId = NewType("RoomId", str)
"""A group chat: `hosted_rooms.room_id`."""

OWNER_PREFIX = "gateway.hosted.owner.v1:"   # `state_meta` key of a room this profile's gateway owns
POST_PREFIX, NOTICE_PREFIX = "cron:", "cron-notice:"
MAX_TEXT_BYTES = 64 * 1024
MAX_EVENTS_PER_ROOM = 50_000
MAX_ROOM_EVENT_BYTES = 256 * 1024 * 1024
MAX_GATEWAY_EVENT_BYTES = 16 * 1024 * 1024
MAX_ACTOR_ID_CHARS, MAX_ACTOR_LABEL_CHARS = 128, 200
TRUNCATED = "\n\n[Output truncated to fit the room.]"
_ADDRESS = re.compile(r"(?P<room>[A-Za-z0-9][A-Za-z0-9._:-]*)(?:@(?P<profile>[A-Za-z0-9_-]+))?")
_LABEL_DROPPED = re.compile(r"[^A-Za-z0-9._:-]")


@dataclass(frozen=True, slots=True)
class Address:
    room: RoomId
    profile: str | None   # the hosting profile; None: the job's own

    @classmethod
    def parse(cls, text: str) -> Address | None:
        match = _ADDRESS.fullmatch(text.strip())
        return cls(RoomId(match["room"]), match["profile"]) if match else None


@dataclass(frozen=True, slots=True)
class Post:
    room: RoomId
    job_id: str
    job_name: str
    run_key: str    # the execution: a retry of the same run is the same post
    text: str
    notice: bool    # a failure notice, not the run's result


class Refused(Exception):
    """The post cannot go into the room; the message says why, as the job's delivery error."""


def gateway_id(root: Path) -> str | None:
    """This installation's room authority (`install:<id>`, `main`'s `local_authority_gateway_id`), or
    None when the install has no id yet, so owns no room."""
    try:
        text = (root / "install_id").read_text(encoding="utf-8-sig").strip().lower()
    except OSError:
        return None
    return f"install:{text}" if re.fullmatch(r"[0-9a-f]{32}", text) else None


def post(db: Database, authority: str | None, item: Post, now: float) -> tuple[int, bool]:
    """Append *item* to its room's log: (its seq, whether it was posted before). Raises `Refused`."""
    digest = hashlib.sha256("\0".join((item.room, item.job_id, item.run_key, str(item.notice))).encode()).hexdigest()
    event_id = f"cron-post:{digest[:40]}"
    prefix = NOTICE_PREFIX if item.notice else POST_PREFIX
    label = _LABEL_DROPPED.sub("-", item.job_id)[:MAX_ACTOR_ID_CHARS - len(prefix)] or "job"
    actor = _compact({"kind": "user", "id": f"{prefix}{label}",
                      "display_name": (item.job_name or item.job_id)[:MAX_ACTOR_LABEL_CHARS]})
    text = _fitted(item.text).strip()
    if not text:
        raise Refused("nothing to post")
    payload = _compact({"text": text, "thread_id": f"cron-{digest[:24]}"})

    def write(conn: sqlite3.Connection) -> tuple[int, bool]:
        existing = conn.execute("SELECT seq FROM hosted_room_events WHERE room_id = ? AND event_id = ?",
                                (item.room, event_id)).fetchone()
        if existing is not None:   # this run was posted (a re-rendered retry keeps the first post)
            return int(existing[0]), True
        room = _owned_room(conn, item.room, authority)
        seq, epoch, used = int(room[0]), int(room[1]), int(room[2])
        size = len((event_id + "message.user" + actor + payload).encode("utf-8"))
        if seq - 1 >= MAX_EVENTS_PER_ROOM:
            raise Refused("This Group Chat reached its history limit. Start a new Group Chat to continue.")
        total = int(conn.execute("SELECT COALESCE(SUM(event_bytes), 0) FROM hosted_rooms").fetchone()[0])
        if used + size > MAX_ROOM_EVENT_BYTES or total + size > MAX_GATEWAY_EVENT_BYTES:
            raise Refused("This Group Chat reached its storage limit. Start a new Group Chat to continue.")
        conn.execute("INSERT INTO hosted_room_events (room_id, seq, event_id, kind, actor_json, authority_epoch,"
                     " payload_json, created_at) VALUES (?, ?, ?, 'message.user', ?, ?, ?, ?)",
                     (item.room, seq, event_id, actor, epoch, payload, now))
        conn.execute("UPDATE hosted_rooms SET next_seq = ?, event_bytes = event_bytes + ?, updated_at = ?"
                     " WHERE room_id = ?", (seq + 1, size, now, item.room))
        return seq, False

    return db.write(write)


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


def _fitted(text: str) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= MAX_TEXT_BYTES:
        return text
    return encoded[:MAX_TEXT_BYTES - len(TRUNCATED.encode())].decode("utf-8", "ignore") + TRUNCATED


def _compact(value: dict[str, str]) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
