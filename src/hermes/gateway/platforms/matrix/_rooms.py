"""What the bot knows of its rooms, from the sync stream, and the two files `main` kept for Matrix.

`Rooms` follows each joined room's state as `/sync` delivers it (name, topic, canonical alias,
joined members and their display names, encryption) and the account's `m.direct` list. A room is
a DM when it has at most two joined members, or, with the count unknown, when `m.direct` lists it
and it has no explicit name (`main`: clients auto-name 1:1 rooms, so the name alone proves
nothing).

`Threads` is `<home>/matrix_threads.json`: the threads the bot took part in (a JSON list, newest
last, 500 kept), where a reply needs no mention. `SyncToken` is `<store>/sync_token.json`
(`{"user_id", "next_batch", "saved_at"}`), the cursor a restart resumes from when catch-up is on;
`<store>` is `<home>/matrix/store` when that legacy directory holds files, else
`<home>/platforms/matrix/store`.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.fs import MISSING, read_json, write_json

log = logging.getLogger("hermes.gateway.platforms.matrix")

THREADS_KEPT = 500


@dataclass(slots=True)
class Room:
    name: str | None = None
    topic: str | None = None
    alias: str | None = None
    members: dict[str, str | None] = field(default_factory=dict)   # joined user -> display name
    joined: int | None = None       # the server's summary, when it sent one
    encrypted: bool = False

    @property
    def count(self) -> int | None:
        return self.joined if self.joined is not None else (len(self.members) or None)

    def apply(self, event: dict[str, Any]) -> None:
        """One state event."""
        kind, content = event.get("type"), event.get("content")
        if not isinstance(content, dict) or "state_key" not in event:
            return
        if kind == "m.room.name":
            self.name = str(content.get("name") or "").strip() or None
        elif kind == "m.room.topic":
            self.topic = str(content.get("topic") or "").strip() or None
        elif kind == "m.room.canonical_alias":
            self.alias = str(content.get("alias") or "").strip() or None
        elif kind == "m.room.encryption":
            self.encrypted = True
        elif kind == "m.room.member":
            user = str(event.get("state_key") or "")
            if content.get("membership") == "join":
                name = content.get("displayname")
                self.members[user] = str(name) if isinstance(name, str) and name.strip() else None
            else:
                self.members.pop(user, None)


@dataclass(slots=True)
class Rooms:
    rooms: dict[str, Room] = field(default_factory=dict)
    direct: frozenset[str] = frozenset()

    def absorb(self, sync: dict[str, Any]) -> None:
        """The state a sync response carries."""
        for event in _events(sync.get("account_data")):
            if event.get("type") == "m.direct" and isinstance(event.get("content"), dict):
                self.direct = frozenset(str(r) for rooms in event["content"].values() if isinstance(rooms, list)
                                        for r in rooms if isinstance(r, str))
        joined = (sync.get("rooms") or {}).get("join") or {}
        for room_id, data in joined.items() if isinstance(joined, dict) else ():
            if not isinstance(data, dict):
                continue
            room = self.rooms.setdefault(str(room_id), Room())
            summary = data.get("summary") or {}
            if isinstance(summary, dict) and isinstance(summary.get("m.joined_member_count"), int):
                room.joined = summary["m.joined_member_count"]
            for event in [*_events(data.get("state")), *_events(data.get("timeline"))]:
                room.apply(event)
        left = (sync.get("rooms") or {}).get("leave") or {}
        for room_id in left if isinstance(left, dict) else ():
            self.rooms.pop(str(room_id), None)

    def learn_members(self, room_id: str, members: dict[str, Any]) -> None:
        """The answer of `GET /rooms/{id}/joined_members`, for a room sync said nothing about."""
        room = self.rooms.setdefault(room_id, Room())
        for user, profile in members.items():
            name = profile.get("display_name") if isinstance(profile, dict) else None
            room.members[str(user)] = str(name) if isinstance(name, str) and name.strip() else None
        room.joined = len(members)

    def is_dm(self, room_id: str) -> bool:
        room = self.rooms.get(room_id)
        count = room.count if room else None
        return (count is not None and count <= 2) or (room_id in self.direct and not (room and room.name))

    def label(self, room_id: str) -> str:
        room = self.rooms.get(room_id)
        return (room.name or room.alias or room_id) if room else room_id

    def display_name(self, room_id: str, user_id: str) -> str:
        """A member's display name in the room, else the localpart of the user id."""
        room = self.rooms.get(room_id)
        name = room.members.get(user_id) if room else None
        if name:
            return name
        return user_id[1:].split(":")[0] if user_id.startswith("@") and ":" in user_id else user_id


def _events(block: Any) -> Iterable[dict[str, Any]]:
    events = block.get("events") if isinstance(block, dict) else None
    return [e for e in events if isinstance(e, dict)] if isinstance(events, list) else []


class Threads:
    """The threads the bot took part in, kept in `main`'s file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        loaded = read_json(path)
        self._ids: dict[str, None] = dict.fromkeys(str(i) for i in loaded) if isinstance(loaded, list) else {}

    def __contains__(self, thread_id: object) -> bool:
        return str(thread_id) in self._ids

    async def mark(self, thread_id: str) -> None:
        if thread_id in self._ids:
            return
        self._ids[thread_id] = None
        while len(self._ids) > THREADS_KEPT:
            del self._ids[next(iter(self._ids))]
        try:
            await asyncio.to_thread(write_json, self.path, list(self._ids), indent=None)
        except OSError as error:
            log.warning("Matrix: could not save %s: %s", self.path, error)


def store_dir(home: Path) -> Path:
    legacy = home / "matrix" / "store"
    with contextlib.suppress(OSError):
        if legacy.is_dir() and any(legacy.iterdir()):
            return legacy
    return home / "platforms" / "matrix" / "store"


@dataclass(frozen=True, slots=True)
class Cursor:
    token: str
    saved_at: float


class SyncToken:
    """The saved sync cursor of one account."""

    def __init__(self, path: Path, user_id: str) -> None:
        self.path = path
        self.user_id = user_id
        self._failed = False

    def load(self) -> Cursor | None:
        try:
            data = read_json(self.path)
        except OSError:
            return None
        if data is MISSING or not isinstance(data, dict) or data.get("user_id") != self.user_id:
            return None
        token, saved_at = data.get("next_batch"), data.get("saved_at")
        if isinstance(token, str) and token and type(saved_at) in (int, float):
            return Cursor(token, float(saved_at))
        return None

    async def save(self, token: str) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            await asyncio.to_thread(write_json, self.path, {"user_id": self.user_id, "next_batch": token,
                                                            "saved_at": time.time()}, indent=None)
            self._failed = False
        except OSError as error:
            if not self._failed:
                log.warning("Matrix: could not save catch-up checkpoint %s; catch-up after a restart is skipped "
                            "until a checkpoint is saved again: %s", self.path, error)
            self._failed = True
            with contextlib.suppress(OSError):
                self.path.unlink(missing_ok=True)

    def remove(self) -> None:
        """Catch-up is off: a stale cursor must not replay old messages when it is turned on again."""
        try:
            self.path.unlink(missing_ok=True)
        except OSError as error:
            log.warning("Matrix: could not remove disabled catch-up checkpoint %s (re-enabling catch-up may "
                        "repeat messages): %s", self.path, error)
