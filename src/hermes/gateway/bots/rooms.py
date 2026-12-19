"""One cron result posted into a group chat (`deliver: room:<id>[@<profile>]`), as `main`'s
`cron/scheduler_delivery_room.py` posts it: one `message.user` event in the room's log, labelled with
the job's name, written once per (room, job, execution, notice) whatever retries it.

A room lives in the `state.db` of the profile hosting it. A post goes only into a room this
installation's gateway owns (its owner key is in that store and its authority is this install's
id); the room's driver, which wakes the members a post @mentions, is not here.
"""
import asyncio
import functools
import hashlib
import logging
import os
import re
import sqlite3
import subprocess
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.config import layers
from hermes.core.config.views import HostedRoomsDiscussionSection, HostedRoomsSection
from hermes.core.fs import FileLock, atomic_write
from hermes.core.platform import system_tool
from hermes.gateway.bots import grants, peer_seats, peer_turns
from hermes.gateway.bots.peer_client import PeerClient
from hermes.gateway.bots.peer_turns import PeerRun
from hermes.rpc import events as ev
from hermes.rpc.group_types import GroupDecision, MemberAnswering, PeerRoute, RegisterRoomMember, RoomMemberRegistered
from hermes.rpc.types import ApprovalAnswer, ApprovalPrompt
from hermes.store.rooms import (
    MAX_TEXT_BYTES,
    DiscussionLimits,
    Group,
    GroupMember,
    Refused,
    RoomBook,
    RoomId,
    Routing,
    append,
    compact,
    run_request,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.bots.lanes import Peers
    from hermes.rpc.host import App
    from hermes.rpc.types import PromptId, SessionId
    from hermes.store.db import Database

POST_PREFIX, NOTICE_PREFIX = "cron:", "cron-notice:"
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
    actor = compact({"kind": "user", "id": f"{prefix}{label}",
                      "display_name": (item.job_name or item.job_id)[:MAX_ACTOR_LABEL_CHARS]})
    text = _fitted(item.text).strip()
    if not text:
        raise Refused("nothing to post")
    payload = compact({"text": text, "thread_id": f"cron-{digest[:24]}"})

    def write(conn: sqlite3.Connection) -> tuple[int, bool]:
        return append(conn, item.room, authority, event_id, "message.user", actor, payload, now, replay_first=True)

    return db.write(write)


def _fitted(text: str) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= MAX_TEXT_BYTES:
        return text
    return encoded[:MAX_TEXT_BYTES - len(TRUNCATED.encode())].decode("utf-8", "ignore") + TRUNCATED


def _authority(root: Path) -> str:
    """Share main's identity file and first-use lock across all the profiles."""
    with FileLock(root / ".install_id.lock"):
        current = gateway_id(root)
        if current is not None:
            return current
        path = root / "install_id"
        if path.exists():
            raise Refused("The gateway identity file is unreadable or invalid.")
        identifier = uuid.uuid4().hex
        atomic_write(path, identifier + "\n", mode=0o600)
        return "install:" + identifier


def discussion_limits(config: Mapping[str, object]) -> DiscussionLimits:
    """The hosting profile sets both ceilings. Ignore an invalid section as a unit."""
    rooms = layers.get(config, *HostedRoomsSection.PATH, default={})
    settings = rooms.get("discussion", {}) if isinstance(rooms, Mapping) else None
    # Budgets are stricter than ordinary numeric preferences. Reject explicit nulls, strings
    # and integral floats before the view can coerce them or substitute individual defaults.
    if isinstance(settings, Mapping) and all(
        type(settings[key]) is int for _, key, _ in HostedRoomsDiscussionSection.FIELDS if key in settings
    ):
        limits = HostedRoomsDiscussionSection.parse(settings)
        if limits.max_rounds > 0 and limits.max_messages > 0:
            return DiscussionLimits(limits.max_rounds, limits.max_messages)
    logging.getLogger(__name__).warning("Ignoring invalid hosted_rooms.discussion limits in config.yaml")
    return DiscussionLimits()


@dataclass(frozen=True, slots=True)
class MemberRun:
    """A member attempt the driver runs now, in that member profile's conversation for the room."""
    app: App
    session: SessionId
    task: str
    attempt: int


class LocalGroups:
    def __init__(self, home: Home, db: Database, peers: Peers, environ: Mapping[str, str],
                 limits: DiscussionLimits) -> None:
        self.home = home
        self.limits = limits
        self.environ = environ
        self.db = db
        self.peers = peers
        self.loop = asyncio.get_running_loop()
        self.wake = asyncio.Event()
        self.runs: dict[RoomId, MemberRun | PeerRun] = {}
        """Memory only: what a restart loses is a held turn, read from the room log."""
        self.shown: dict[RoomId, MemberAnswering | None] = {}
        """The live activity each group's page was last told about (`moved`), owned by the driver's loop."""

    def _run(self, room: RoomId, task: str, attempt: int) -> MemberRun | PeerRun | None:
        run = self.runs.get(room)
        return run if run is not None and (run.task, run.attempt) == (task, attempt) else None

    def answering(self, room: RoomId, task: str, attempt: int) -> MemberAnswering | None:
        """What the member does now in this exact attempt, while the driver runs it (here or on its own gateway)."""
        run = self._run(room, task, attempt)
        if isinstance(run, PeerRun):
            return run.answering()
        if run is None:
            return None
        return MemberAnswering.of(run.app.services.live.streams.state(run.session), run_request(task, attempt))

    def approve(self, room: RoomId, task: str, attempt: int, prompt: PromptId,
                decision: GroupDecision) -> bool:
        """Answer the member's own approval prompt: only one this attempt opened and still waits on."""
        run = self._run(room, task, attempt)
        if isinstance(run, PeerRun):
            return run.approve(prompt, decision)
        if run is None:
            return False
        live = run.app.services.live
        state = live.streams.state(run.session)
        if state.turn is None or state.turn.request != run_request(task, attempt) or not any(
                isinstance(p, ApprovalPrompt) and p.id == prompt and p.turn == state.turn.id for p in state.prompts):
            return False
        return live.respond(run.session, prompt, ApprovalAnswer(decision=decision))

    def notify(self) -> None:
        """A client changed a group: the driver looks at once, and every open group page reads again."""
        self._changed(None)
        self.loop.call_soon_threadsafe(self.wake.set)

    def changed(self, room: RoomId) -> None:
        """The driver moved *room* (an answer, a hold, a pause): its open pages read it again."""
        self.shown.pop(room, None)
        self._changed((room,))

    def moved(self, room: RoomId) -> None:
        """While a member answers: tell the room's pages only when what they show live has changed (a tool, an
        approval), not at every look the driver takes."""
        run = self.runs.get(room)
        now = None if run is None else self.answering(room, run.task, run.attempt)
        if room in self.shown and self.shown[room] == now:
            return
        self.shown[room] = now
        self._changed((room,))

    def _changed(self, rooms: tuple[RoomId, ...] | None) -> None:
        app = self.peers(self.home.profile.name)
        if app is not None:
            app.services.streams.emit(None, ev.GroupsChanged(room_ids=rooms))

    def book(self, *, create: bool = False) -> RoomBook | None:
        authority = gateway_id(self.home.root)
        if authority is None:
            if not create:
                return None
            authority = _authority(self.home.root)
        owner = f"uid:{os.getuid()}" if os.name != "nt" else _windows_owner()
        return RoomBook(self.db, owner, authority, self.limits,
                        grant_expiry=lambda grant: grants.hard_expiry(grant, time.time()), paused=self.changed)

    def register_peer(self, book: RoomBook, params: RegisterRoomMember) -> RoomMemberRegistered:
        return peer_seats.register(book, params, PeerClient)

    def peer_routes(self, book: RoomBook, group: Group) -> tuple[PeerRoute, ...]:
        """Each pinned member's route as stored here, and when its grant stops starting turns."""
        routes = []
        for member in group.members:
            if member.peer is None:
                continue
            link = book.peer_link(group.room_id, member.member_id)
            if link is None:
                routes.append(PeerRoute(member_id=member.member_id, status="missing"))
                continue
            match link.status:
                case "ready" | "needs_reauthorization" as status:
                    pass
                case _:
                    status = "unavailable"
            routes.append(PeerRoute(member_id=member.member_id, status=status,
                                    renew_by=grants.dispatch_expiry(link.grant)))
        return tuple(routes)

    def close_held(self, book: RoomBook, room: RoomId, task: str, attempt: int) -> bool:
        """Before a held turn is discarded: a member on another computer must never start it there afterwards. False
        when its gateway could not confirm that (the turn stays held)."""
        turn = book.peek(room)
        if turn is None or (turn.request, turn.attempt) != (task, attempt) or not turn.held:
            return True   # the store refuses the discard itself
        member = turn.lead if isinstance(turn, Routing) else turn.member
        return member is None or member.peer is None or peer_turns.close_attempt(book, turn, member)

    def retry_held(self, book: RoomBook, room: RoomId, task: str, attempt: int) -> None:
        """Retry a held turn as main does: a member on another computer may already run this attempt, so it is reopened
        at its own generation once that gateway answers (`_retry_deferred`); a member here runs a new attempt."""
        turn = book.peek(room)
        member = None if turn is None else turn.lead if isinstance(turn, Routing) else turn.member
        if turn is None or (turn.request, turn.attempt) != (task, attempt) or not turn.held or member is None \
                or member.peer is None:
            book.retry(room, task, attempt)   # the store refuses a turn that is no longer held
            return
        peer_turns.check_retry(book, turn, member)
        book.reopen(room, task, attempt)

    def check_members(self, members: tuple[GroupMember, ...]) -> None:
        for member in members:
            # A peer is served by its own gateway: `groups.peer.register` checks it there, by a live probe.
            if member.peer is None and self.peers(member.profile) is None:
                raise Refused(f"This gateway is not serving profile {member.profile!r}.")


@functools.cache
def _windows_owner() -> str:
    """Use the same OS account SID as main's native client tickets."""
    try:
        result = subprocess.run([system_tool("whoami"), "/user", "/fo", "csv", "/nh"],
                                stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=5,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        raise Refused("Could not read this Windows account's identity.") from None
    # Only the last column is an SID. The account name can contain non-ASCII bytes.
    found = re.search(rb',"(S-1-(?:[0-9]+-)+[0-9]+)"\s*\Z', result.stdout)
    if not found:
        raise Refused("Could not read this Windows account's identity.")
    return "sid:" + found[1].decode("ascii")
