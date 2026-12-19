"""Gateway-owned Bot Mode rooms in the hosting profile's state.db.

Ownership is independent of the current authority. Never claim an existing room by
supplying its id. Each append checks both fences and advances its cursor in one write.
"""

import hashlib
import json
import re
import sqlite3
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Literal, NewType

from hermes.core.json import JsonObject
from hermes.core.units import epoch_seconds
from hermes.store import room_files, room_links, room_replicas
from hermes.store.room_files import GroupAttachment as GroupAttachment
from hermes.store.room_files import PublishedFile, manifest, published
from hermes.store.room_links import OwedRevoke, RemoteRun, RoomLinkRow
from hermes.store.room_replicas import Authority, Demoted, Ingested, Promoted, ReplicaPage, ReplicaState

if TYPE_CHECKING:
    from hermes.store.db import Database

RoomId = NewType("RoomId", str)
InstallId = NewType("InstallId", str)
"""An install's id as a group's seats name it (`home_install_id`: the install that hosts the group)."""
MemberId = NewType("MemberId", str)
"""A member's identity in a group's log: a local member's profile, a member on another computer its own id."""
QUEUE_PREFIX = "hermes.group.pending.v1:"
ATTEMPT_PREFIX = "hermes.group.attempt.v1:"
"""state_meta key of a room's retried turns: {task request: attempt}. Pruned when the room's queue empties."""
REOPEN_PREFIX = "hermes.group.reopened.v1:"
"""state_meta key of a room's held attempts reopened at their own generation: {"<task>:<attempt>": holds reopened}
(main's `reopen_deferred_task`: a member on another computer may already run that attempt). Pruned with the queue."""
STOPPED, DISCARDED = "Stopped by user", "Discarded by user"
"""`turn.cancelled` reasons: a Stop ends the discussion; a discarded turn ends only for its member."""
UNAVAILABLE = "member_unavailable"
"""`turn.deferred` reason (main's): the member's process ended during the turn and its outcome is unknown."""
OWNER_PREFIX = "gateway.hosted.owner.v1:"
CONTROL = '{"id":"room-control","kind":"system"}'
MAX_TEXT_BYTES = 64 * 1024
MAX_EVENTS_PER_ROOM = 50_000
MAX_ROOM_EVENT_BYTES = 256 * 1024 * 1024
MAX_GATEWAY_EVENT_BYTES = 16 * 1024 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
# Shared with main. Homes that have never used auto-routing don't have this table yet.
_ROUTER_CLAIMS = """CREATE TABLE IF NOT EXISTS hosted_room_router_claims (
    room_id TEXT NOT NULL, discussion_event_id TEXT NOT NULL, owner TEXT NOT NULL, expires_at REAL NOT NULL,
    PRIMARY KEY(room_id, discussion_event_id))"""
_ROUTER_LEASE_SECONDS = 120


class Refused(Exception):
    """A room action cannot be completed. Safe to show to the caller."""


@dataclass(frozen=True, slots=True, kw_only=True)
class PeerSeat:
    """A member another install's gateway serves, pinned when the group was made (main's member target of kind
    "peer"): its own id in the room, that gateway's installation id and the digest of the catalog it advertised.
    Only a grant that gateway signs for this seat, under that catalog, can seat it (`groups.peer.register`)."""

    member_id: MemberId
    installation_id: str
    capability_digest: str


@dataclass(frozen=True, slots=True)
class GroupMember:
    profile: str
    """The profile that answers: here for a local member, on the member's own gateway for a peer."""
    handle: str
    display_name: str
    peer: PeerSeat | None = None

    @property
    def member_id(self) -> MemberId:
        """The member's identity in the room log (main's `member_id`): a local member's profile, a peer's own id."""
        return self.peer.member_id if self.peer is not None else MemberId(self.profile)

    def target(self) -> dict[str, str]:
        """main's members_json `target`. A peer's `peer_id` is its installation, as main's desktop writes it."""
        if self.peer is None:
            return {"kind": "local", "profile": self.profile}
        return {"kind": "peer", "peer_id": self.peer.installation_id, "installation_id": self.peer.installation_id,
                "profile": self.profile, "capability_digest": self.peer.capability_digest}


@dataclass(frozen=True, slots=True)
class GroupVersion:
    room_id: RoomId
    epoch: int
    revision: int
    latest: int


@dataclass(frozen=True, slots=True)
class GroupPause:
    seq: int
    discussion: str
    messages: int
    can_continue: bool


@dataclass(frozen=True, slots=True)
class DiscussionLimits:
    max_rounds: int = 3
    max_messages: int = 10

    def __post_init__(self) -> None:
        if any(type(n) is not int or n <= 0 for n in (self.max_rounds, self.max_messages)):
            raise ValueError("Group discussion limits must be positive integers.")


MAX_CONTINUES = 5


@dataclass(frozen=True, slots=True)
class GroupSettings:
    purpose: str
    notes: str
    routing: Literal["everyone", "lead", "auto"]
    lead_member_id: str

    def normalized(self) -> GroupSettings:
        purpose = " ".join(self.purpose.split())
        notes = self.notes.strip()
        if len(purpose) > 500:
            raise Refused("Purpose must be at most 500 characters.")
        if len(notes.encode()) > 4096:
            raise Refused("Shared notes must be at most 4096 bytes.")
        if self.routing not in ("everyone", "lead", "auto"):
            raise Refused("Unknown routing mode.")
        lead = self.lead_member_id.strip() if self.routing == "lead" else ""
        if self.routing == "lead" and not lead:
            raise Refused("Select an agent to lead this group.")
        return GroupSettings(purpose, notes, self.routing, lead)


def _settings(payload: str | None) -> GroupSettings:
    # The first version of room.context_set predates routing.
    row = json.loads(payload) if payload else {}
    return GroupSettings(row.get("purpose", ""), row.get("notes", ""),
                         row.get("routing", "everyone"), row.get("lead_member_id", ""))


@dataclass(frozen=True, slots=True)
class Group:
    room_id: RoomId
    name: str
    members: tuple[GroupMember, ...]
    revision: int
    epoch: int
    latest: int
    local: bool
    """This gateway drives every seat (its own profiles, and members pinned to other computers' gateways); False for a
    group stored by a newer gateway with seats of another kind: it reads, but nothing runs or changes it here."""
    settings: GroupSettings
    authority: str
    """The gateway that hosts the group now (main's `authority_gateway_id`, `install:<id>`): what a member's gateway on
    another computer seats the member for."""

    @property
    def version(self) -> GroupVersion:
        return GroupVersion(self.room_id, self.epoch, self.revision, self.latest)


@dataclass(frozen=True, slots=True)
class GroupAssignment:
    """A published routing decision. Only automatic routing may pick everyone (no ids)."""

    lead_member_id: str | None
    member_ids: tuple[str, ...]
    fallback: bool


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
    assignment: GroupAssignment | None = None
    attachments: tuple[GroupAttachment, ...] = ()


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
    ids: set[str] = set()
    seats = []
    for member in members:
        pin = (member.peer.member_id, member.peer.installation_id, member.peer.capability_digest) if member.peer else ()
        if not all(_IDENTIFIER.fullmatch(part) for part in (member.handle, member.profile, *pin)):
            raise Refused("Invalid agent profile or handle.")
        if member.handle.casefold() in handles:
            raise Refused("Choose distinct handles. @all and @everyone are reserved.")
        # Two computers may each lend their own `default`: only the profiles served here must differ (main's
        # canonicalGroupRoster), and every member id.
        if (member.peer is None and member.profile.casefold() in profiles) or member.member_id.casefold() in ids:
            raise Refused("Choose distinct profiles.")
        if len(member.display_name) > 200:
            raise Refused("An agent name is too long.")
        if member.peer is None:
            profiles.add(member.profile.casefold())
        ids.add(member.member_id.casefold())
        handles.add(member.handle.casefold())
        seats.append({"member_id": member.member_id, "profile": member.profile, "handle": member.handle,
                      "display_name": member.display_name.strip(), "target": member.target()})
    return compact(seats)


def _rows(conn: sqlite3.Connection) -> sqlite3.Cursor:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor


_GROUPS = """SELECT r.*, (
    SELECT payload_json FROM hosted_room_events e
    WHERE e.room_id = r.room_id AND e.kind = 'room.context_set'
    ORDER BY seq DESC LIMIT 1
) AS settings FROM hosted_rooms r"""


def _member(seat: JsonObject) -> GroupMember:
    """One stored seat (main's members_json entry). A peer seat counts only with its gateway pinned."""
    target = seat.get("target")
    pin = target if isinstance(target, dict) else {}
    installation, digest = pin.get("installation_id"), pin.get("capability_digest")
    peer = None
    if pin.get("kind") == "peer" and isinstance(installation, str) and installation and isinstance(digest, str) \
            and digest:
        peer = PeerSeat(member_id=MemberId(str(seat["member_id"])), installation_id=installation,
                        capability_digest=digest)
    return GroupMember(str(seat["profile"]), str(seat["handle"]), str(seat.get("display_name") or ""), peer)


def _group(row: sqlite3.Row) -> Group:
    seats = json.loads(row["members_json"])
    members = tuple(_member(seat) for seat in seats)
    # Every seat is one this gateway drives: its own profile under that profile's id, or a member on another computer
    # pinned to that computer's gateway. A seat of any other shape (a gateway newer than this one) waits for it.
    local = all((seat["profile"] == seat.get("member_id") and (not seat.get("target") or seat["target"] == {
        "kind": "local", "profile": seat["profile"]})) or member.peer is not None
        for seat, member in zip(seats, members, strict=True))
    return Group(RoomId(row["room_id"]), row["name"], members, row["revision"], row["authority_epoch"],
                 row["next_seq"] - 1, local, _settings(row["settings"]), row["authority_gateway_id"])


def _event(row: sqlite3.Row) -> GroupEvent:
    actor = json.loads(row["actor_json"])
    payload = json.loads(row["payload_json"])
    kind = row["kind"]
    text = payload.get("text", "")
    assignment = None
    if kind == "room.context_set":
        text = "Group settings changed"
    elif kind in {"room.assignment", "room.routed"}:
        assignment = GroupAssignment(payload.get("lead_member_id"), tuple(payload["member_ids"]), payload["fallback"])
    elif kind == "room.members_changed":
        before = [seat["handle"] for seat in payload["previous_members"]]
        after = [seat["handle"] for seat in payload["members"]]
        changes = ["Added @" + h for h in after if h not in before]
        changes.extend("Removed @" + h for h in before if h not in after)
        text = " · ".join(changes) or "Member order changed"
    elif kind in {"turn.failed", "turn.cancelled"}:
        # Old gateways may persist private diagnostic details in the failure payload.
        text = ("Agent could not reply." if kind == "turn.failed" else
                "Discarded" if payload.get("reason") == DISCARDED else "Stopped")
    elif kind == "turn.deferred":
        text = "Turn deferred"
    elif kind == "room.activity" and payload.get("status") == "bounded":
        text = "Discussion paused"
    elif kind == "room.activity" and payload.get("reason_code") == "stopped":
        text = "Stopped"
    elif kind == "room.continued":
        text = "Continued"
    files = manifest(payload.get("attachments")) if kind in ("message.user", "message.member") else ()
    return GroupEvent(row["seq"], row["event_id"], kind, actor["id"], actor.get("display_name") or actor["id"],
                      text, row["created_at"], payload.get("discussion_event_id", row["event_id"]), assignment, files)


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
    disband = kind == "room.disbanded"
    if not disband and seq - 1 >= MAX_EVENTS_PER_ROOM:
        raise Refused("This Group Chat reached its history limit. Start a new Group Chat to continue.")
    total = int(conn.execute("SELECT COALESCE(SUM(event_bytes), 0) FROM hosted_rooms").fetchone()[0])
    if not disband and (used + size > MAX_ROOM_EVENT_BYTES or total + size > MAX_GATEWAY_EVENT_BYTES):
        raise Refused("This Group Chat reached its storage limit. Start a new Group Chat to continue.")
    conn.execute("INSERT INTO hosted_room_events (room_id, seq, event_id, kind, actor_json, authority_epoch,"
                 " payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (room, seq, event_id, kind, actor, epoch, payload, now))
    conn.execute("UPDATE hosted_rooms SET next_seq = ?, event_bytes = event_bytes + ?, updated_at = ?"
                 " WHERE room_id = ?", (seq + 1, size, now, room))
    if kind == "message.user" and _wakes_members(conn, room, actor, payload):
        # Scheduling is committed with the post. Imported history never fires new turns.
        conn.execute("INSERT INTO state_meta(key, value) VALUES (?, json_array(?)) ON CONFLICT(key)"
                     " DO UPDATE SET value = json_insert(value, '$[#]', ?)", (QUEUE_PREFIX + room, event_id, event_id))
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


def _pending(conn: sqlite3.Connection, room: RoomId) -> tuple[str, ...]:
    row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (QUEUE_PREFIX + room,)).fetchone()
    return tuple(json.loads(row[0])) if row else ()


def run_request(task: str, attempt: int) -> str:
    return task if attempt == 1 else f"{task}.{attempt}"


def _attempts(conn: sqlite3.Connection, room: RoomId) -> dict[str, int]:
    row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (ATTEMPT_PREFIX + room,)).fetchone()
    return json.loads(row[0]) if row else {}


def _reopened(conn: sqlite3.Connection, room: RoomId) -> dict[str, int]:
    row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (REOPEN_PREFIX + room,)).fetchone()
    return json.loads(row[0]) if row else {}


def _holds(conn: sqlite3.Connection, room: RoomId, task: str, attempt: int) -> int:
    """How many times this attempt was held (`turn.deferred` at its generation)."""
    return int(conn.execute(
        "SELECT COUNT(*) FROM hosted_room_events WHERE room_id = ? AND kind = 'turn.deferred'"
        " AND json_extract(payload_json, '$.task_id') = ? AND json_extract(payload_json, '$.execution_generation') = ?",
        (room, task, attempt)).fetchone()[0])


@dataclass(frozen=True, slots=True)
class Discussion:
    group: Group
    post: GroupEvent
    member: GroupMember
    index: int
    thread: str
    context: tuple[GroupEvent, ...]
    last: bool
    round_index: int = 0
    reply_required: bool = False
    attempt: int = 1
    """The execution generation: 1, then one more per Retry (main's `execution_generation`)."""
    held: bool = False
    """Deferred at this attempt: the member's run ended with the gateway, its outcome unknown. Retry or Discard."""

    @property
    def request(self) -> str:
        """The turn's task id in the room log: the same across Retry."""
        identity = (self.group.room_id, self.group.epoch, self.post.event_id, self.member.member_id)
        # Keep receipts from before multi-round discussions valid across an upgrade.
        key = (*identity, self.round_index) if self.round_index else identity
        return "group-" + hashlib.sha256(compact(key).encode()).hexdigest()[:40]

    @property
    def run_request(self) -> str:
        """The member registry's request id of this attempt. A retry is a new request, never a resend."""
        return run_request(self.request, self.attempt)


def _lead_handles(text: str) -> set[str]:
    """The first assignment wins, even if it names nobody on the roster.

    A lead may include examples, braces and other JSON in its explanation.
    Only the lead has this latitude. The automatic router has a strict schema.
    """
    decoder = json.JSONDecoder()
    for opening in re.finditer(r'\{(?=\s*")', text):
        try:
            answer, _ = decoder.raw_decode(text, opening.start())
        except (ValueError, RecursionError):
            continue
        if "assign" in answer:
            picks = answer["assign"]
            if isinstance(picks, list):
                return {item.strip().lstrip("@").casefold() for item in picks if isinstance(item, str)}
            break
    return set()


@dataclass(frozen=True, slots=True)
class Routing:
    """A private decision before any public reply. A missing lead means the owner's tool-free router."""

    group: Group
    post: GroupEvent
    thread: str
    context: tuple[GroupEvent, ...]
    lead: GroupMember | None
    claim: str | None = None
    attempt: int = 1
    held: bool = False

    @property
    def request(self) -> str:
        key = (self.group.room_id, self.group.epoch, self.post.event_id, self.group.settings.routing)
        return "route-" + hashlib.sha256(compact(key).encode()).hexdigest()[:40]

    @property
    def run_request(self) -> str:
        return run_request(self.request, self.attempt)

    def decision(self, text: str) -> tuple[str, str]:
        """A bad lead answer must never broadcast. A failed automatic router defaults to everyone."""
        common = {"discussion_event_id": self.post.event_id, "thread_id": self.thread}
        if self.lead is not None:
            names = _lead_handles(text)
            selected = [member.member_id for member in self.group.members if member.handle.casefold() in names]
            return "room.assignment", compact({
                **common, "lead_member_id": self.lead.member_id, "task_id": self.request,
                "member_ids": selected or [self.lead.member_id], "fallback": not selected,
            })

        raw = text.strip()
        if raw.startswith("```"):
            raw = raw.strip("`").removeprefix("json").strip()
        try:
            answer = json.loads(raw)
        except (ValueError, RecursionError):
            answer = None
        data = answer if isinstance(answer, dict) else {}
        choices = data.get("members") if set(data) == {"members"} else None
        roster = {m.handle.casefold(): m.member_id for m in self.group.members}
        selected = []
        if isinstance(choices, list):
            for choice in choices:
                key = choice.strip().lstrip("@").casefold() if isinstance(choice, str) else ""
                if key not in roster or roster[key] in selected:
                    selected = []
                    break
                selected.append(roster[key])
        return "room.routed", compact({
            **common, "member_ids": selected, "everyone": not selected,
            "fallback": not selected and choices != "everyone",
        })


_MENTION = re.compile(r"(?<![\w@])@([A-Za-z0-9][A-Za-z0-9._:-]*)")


def addressed(group: Group, text: str, *, default_all: bool = True) -> tuple[GroupMember, ...]:
    known = {m.handle.casefold() for m in group.members}
    tokens = (name.casefold() for name in _MENTION.findall(text))
    handles = {name if name in known else name.rstrip(".:") for name in tokens}
    if handles.intersection({"all", "everyone"}):
        return group.members
    selected = tuple(member for member in group.members if member.handle.casefold() in handles)
    return selected or (group.members if default_all else ())


def _wakes_members(conn: sqlite3.Connection, room: RoomId, actor: str, payload: str) -> bool:
    # A scheduled report goes in the log. Only an explicit mention asks for a reply.
    author = json.loads(actor)["id"]
    if author.startswith("cron-notice:"):
        return False
    if not author.startswith("cron:"):
        return True
    row = _rows(conn).execute(_GROUPS + " WHERE r.room_id = ?", (room,)).fetchone()
    return bool(addressed(_group(row), json.loads(payload)["text"], default_all=False))


def _require_idle(conn: sqlite3.Connection, group: Group, observed: GroupVersion) -> None:
    room = group.room_id
    if group.version != observed:
        raise Refused("This group changed. Reopen it and try again.")
    if not group.local:
        raise Refused("This group has a member this gateway cannot reach.")
    if _pending(conn, room):
        raise Refused("Finish the current discussion before changing the group.")


def _check_seats(conn: sqlite3.Connection, group: Group, members: tuple[GroupMember, ...]) -> None:
    """A past @handle must continue to refer to the same member throughout the log (main's check_member_edit).
    A member on another gateway is seated only when the group is made, and stays."""
    proposed = {member.member_id.casefold(): member for member in members}
    retained = {member.member_id.casefold(): member for member in group.members}
    handles = {member.handle.casefold(): member.member_id for member in members}
    for key, member in proposed.items():
        old = retained.get(key)
        if member.peer is not None and (old is None or old.peer is None):
            raise Refused("Adding an agent from another gateway is only available when creating a group.")
    if any(member.peer is not None and key not in proposed for key, member in retained.items()):
        raise Refused("An agent from another gateway cannot be removed from this group yet.")
    for member in group.members:
        if proposed.get(member.member_id.casefold(), member) != member:
            raise Refused("An existing member's identity cannot be changed.")
        if handles.get(member.handle.casefold(), member.member_id) != member.member_id:
            raise Refused("A member's handle cannot be transferred to another agent.")
    earlier = conn.execute("SELECT payload_json FROM hosted_room_events"
                           " WHERE room_id = ? AND kind = 'room.members_changed'", (group.room_id,))
    for (data,) in earlier:
        for seat in json.loads(data)["previous_members"]:
            ident, handle = seat["member_id"], seat["handle"]
            other = proposed.get(ident.casefold())
            if handles.get(handle.casefold(), ident) != ident or (other is not None and (
                other.member_id != ident or other.handle != handle or seat["profile"] != other.profile or
                (seat.get("target") and seat["target"] != other.target())
            )):
                raise Refused("A former member's identity cannot be reassigned.")
    if group.settings.routing == "lead" and group.settings.lead_member_id not in {m.member_id for m in members}:
        raise Refused("Choose a different lead before removing that agent.")


@dataclass(frozen=True, slots=True)
class _Bound:
    discussion: str
    thread: str
    grants: int
    reason: str


def _pauses(conn: sqlite3.Connection, group: Group) -> tuple[GroupPause, ...]:
    """Read only coordinates, at the same high-water mark as the visible log."""
    rows = conn.execute(
        "SELECT seq, kind, json_extract(payload_json,'$.discussion_event_id'),"
        " json_extract(payload_json,'$.thread_id'), json_extract(payload_json,'$.status'), event_id"
        " FROM hosted_room_events WHERE room_id=? AND authority_epoch=? AND seq<=?"
        " AND kind IN ('message.user','message.member','room.activity','room.continued',"
        "              'room.members_changed','room.stop_requested','turn.cancelled') ORDER BY seq",
        (group.room_id, group.epoch, group.latest))
    active: dict[str, GroupPause] = {}
    threads: dict[str, str] = {}
    messages: dict[str, int] = {}
    grants: dict[str, int] = {}
    for seq, kind, key, thread, status, event in rows:
        if kind in {"room.stop_requested", "room.members_changed"}:
            active.clear()
            threads.clear()
        elif kind == "message.user":
            if thread in threads:
                active.pop(threads[thread], None)
            threads[thread] = event
        elif kind == "message.member":
            messages[key] = messages.get(key, 0) + 1
        elif kind == "room.continued":
            active.pop(key, None)
            grants[key] = grants.get(key, 0) + 1
        elif kind == "room.activity" and status == "bounded" and threads.get(thread) == key:
            active[key] = GroupPause(seq, key, messages.get(key, 0), grants.get(key, 0) < MAX_CONTINUES)
        else:
            active.pop(key, None)
    return tuple(active.values())


def _respond(group: Group, post: GroupEvent, thread: str, context: tuple[GroupEvent, ...],
             selected: tuple[GroupMember, ...], results: list[sqlite3.Row],
             limits: DiscussionLimits) -> Discussion | _Bound | None:
    """Replay the discussion in event order. Only a peer mention can start another ordinary round."""
    grants, messages, last_reply = 0, 0, -1
    resumes: set[int] = set()
    done: set[tuple[int, str]] = set()
    replies: dict[int, list[tuple[str, str]]] = {}
    seen: dict[str, int] = {}
    for row in results:
        kind = row["kind"]
        if kind == "room.continued":
            grants += 1
            resumes.add(last_reply + 1)
        elif kind in {"turn.settled", "turn.cancelled"}:
            result = json.loads(row["payload_json"])
            if kind == "turn.cancelled" and result.get("reason") != DISCARDED:
                continue
            # A discarded turn is over for its member. Its peers continue the discussion.
            member = result["member_id"]
            done.add((result["round_index"], member))
            seen[member] = max(seen.get(member, 0), result["seen_through_seq"])
        elif kind == "message.member":
            reply = json.loads(row["payload_json"])
            messages += 1
            last_reply = reply["round_index"]
            seen[reply["member_id"]] = row["seq"]
            replies.setdefault(last_reply, []).append((reply["member_id"], reply["text"]))
    if messages >= limits.max_messages * (grants + 1):
        return _Bound(post.event_id, thread, grants, "max_messages")
    cited: set[str] = set()
    for number in range(limits.max_rounds * (grants + 1)):
        members = selected if number == 0 else tuple(m for m in group.members if m.member_id in cited)
        if not members and number in resumes:
            members = group.members
        if members:
            offset = number % len(members)
            ordered = members[offset:] + members[:offset]
            waiting = [m for m in ordered if (number, m.member_id) not in done
                       and seen.get(m.member_id, 0) < context[-1].seq]
            if waiting:
                member = waiting[0]
                watermark = seen.get(member.member_id, 0)
                delta = tuple(event for event in context if event.seq > watermark)
                direct = number == 0 and (member in addressed(group, post.text, default_all=False)
                                          or len(selected) < len(group.members))
                return Discussion(group, post, member, ordered.index(member), thread, delta,
                                  len(waiting) == 1, number, direct)
        if number not in replies:
            return None
        # Freeze each round's roster. A mention during it can only open a seat in the next round,
        # and a peer answering later in this round has already seen that mention.
        cited.clear()
        for speaker, text in replies[number]:
            cited.discard(speaker)
            cited.update(peer.member_id for peer in addressed(group, text, default_all=False)
                         if peer.member_id != speaker)
    return _Bound(post.event_id, thread, grants, "max_rounds")


class RoomBook:
    def __init__(self, db: Database, owner: str, authority: str,
                 limits: DiscussionLimits = DiscussionLimits(),
                 grant_expiry: Callable[[str], float] = lambda _grant: float("inf"),
                 paused: Callable[[RoomId], None] = lambda _room: None) -> None:
        self.db = db
        self.paused = paused
        """Told after a discussion over its limits was paused here (the driver's look, not a client's change)."""
        self.owner = owner
        self.authority = authority
        self.grant_expiry = grant_expiry
        """When a member gateway's grant and all its renewals are dead (unknown: the longest an owed revoke lives)."""
        self.limits = limits

    def _read(self, conn: sqlite3.Connection, room: RoomId) -> sqlite3.Row:
        row = _rows(conn).execute(_GROUPS + " JOIN state_meta m ON m.key = ? || r.room_id"
                           " WHERE r.room_id = ? AND r.disbanded_at IS NULL AND r.authority_gateway_id = ?"
                           " AND m.value = ?", (OWNER_PREFIX, room, self.authority, self.owner)).fetchone()
        if row is None:
            raise Refused("This group is unavailable on this gateway.")
        return row

    def seat(self, room: RoomId, member_id: MemberId) -> tuple[Group, GroupMember | None, bool]:
        """A group this owner hosts here, live or ended, its member *member_id* and whether it was disbanded."""
        def read(conn: sqlite3.Connection) -> tuple[Group, GroupMember | None, bool]:
            row = _rows(conn).execute(_GROUPS + " JOIN state_meta m ON m.key = ? || r.room_id"
                                      " WHERE r.room_id = ? AND r.authority_gateway_id = ? AND m.value = ?",
                                      (OWNER_PREFIX, room, self.authority, self.owner)).fetchone()
            if row is None:
                raise Refused("This group is unavailable on this gateway.")
            group = _group(row)
            member = next((m for m in group.members if m.member_id == member_id), None)
            return group, member, row["disbanded_at"] is not None
        return self.db.read(read)

    def link(self, group: Group, route: RoomLinkRow) -> bool:
        """Store the route to a peer member, with its route identity (kept from an earlier route), only while the
        group is live under the authority epoch it was checked against. False when it ended or moved."""
        def write(conn: sqlite3.Connection) -> bool:
            try:
                live = _group(self._read(conn, group.room_id))
            except Refused:
                return False
            if live.epoch != group.epoch:
                return False
            scope, trace = room_links.route_identity(conn, authority=self.authority, room_id=group.room_id,
                                                     member_id=route.member_id)
            room_links.save(conn, replace(route, cancellation_scope_id=scope, trace_id=trace),
                            now=epoch_seconds(time.time()), expiry=self.grant_expiry)
            return True
        return self.db.write(write)

    def peer_link(self, room: RoomId, member_id: MemberId) -> RoomLinkRow | None:
        return self.db.read(lambda conn: room_links.link(conn, room, member_id))

    def renew_link(self, room: RoomId, member_id: MemberId, previous: str, grant: str) -> None:
        """Swap a route's grant for its renewal, only while the route still holds *previous*."""
        self.db.write(lambda conn: conn.execute(
            "UPDATE hosted_room_links SET grant=?, updated_at=? WHERE room_id=? AND member_id=? AND grant=?",
            (grant, time.time(), room, member_id, previous)))

    def route_status(self, room: RoomId, member_id: MemberId, status: str) -> None:
        self.db.write(lambda conn: room_links.set_status(conn, room, member_id, status, epoch_seconds(time.time())))

    def remote_run(self, attempt: RemoteRun) -> RemoteRun | None:
        return self.db.read(lambda conn: room_links.remote_run(conn, attempt))

    def save_remote_run(self, run: RemoteRun) -> RemoteRun:
        self.db.write(lambda conn: room_links.save_remote_run(conn, run, epoch_seconds(time.time())))
        return run

    def drop_remote_run(self, run: RemoteRun) -> bool:
        return self.db.write(lambda conn: room_links.drop_remote_run(conn, run))

    def owe_revoke(self, room: RoomId, member_id: MemberId, target_url: str, grant: str) -> None:
        """Record that this home must give a grant back to the member's gateway (paid by the gateway's cycle)."""
        self.db.write(lambda conn: room_links.owe_revoke(conn, room_id=room, member_id=member_id,
                                                         target_url=target_url, grant=grant, expiry=self.grant_expiry,
                                                         now=epoch_seconds(time.time())))

    def groups(self) -> tuple[Group, ...]:
        def read(conn: sqlite3.Connection) -> tuple[Group, ...]:
            rows = _rows(conn).execute(_GROUPS + " JOIN state_meta m ON m.key = ? || r.room_id"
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

    def configure(self, observed: GroupVersion, request: str, settings: GroupSettings) -> Group:
        if not _IDENTIFIER.fullmatch(request):
            raise Refused("Invalid group settings identifier.")
        room = observed.room_id
        value = settings.normalized()
        event = "settings-" + hashlib.sha256(request.encode()).hexdigest()[:40]

        def write(conn: sqlite3.Connection) -> Group:
            group = _group(self._read(conn, room))
            if group.epoch != observed.epoch:
                raise Refused("The group authority changed.")
            replay = conn.execute("SELECT kind, payload_json FROM hosted_room_events"
                                  " WHERE room_id = ? AND event_id = ?", (room, event)).fetchone()
            if replay:
                if replay[0] != "room.context_set" or _settings(replay[1]) != value:
                    raise Refused("This settings identifier was already used for another change.")
                return group
            _require_idle(conn, group, observed)
            if value.routing == "lead" and value.lead_member_id not in {m.member_id for m in group.members}:
                raise Refused("The lead must be a member of this group.")
            append(conn, room, self.authority, event, "room.context_set", CONTROL, compact(asdict(value)), time.time())
            return _group(self._read(conn, room))
        return self.db.write(write)

    def replace_members(self, observed: GroupVersion, request: str, members: tuple[GroupMember, ...]) -> Group:
        room = observed.room_id
        if not _IDENTIFIER.fullmatch(request):
            raise Refused("Invalid group edit identifier.")
        seats = roster(members)
        event = "members-" + hashlib.sha256(request.encode()).hexdigest()[:40]

        def write(conn: sqlite3.Connection) -> Group:
            row = self._read(conn, room)
            group = _group(row)
            if group.epoch != observed.epoch:
                raise Refused("The group authority changed.")
            replay = conn.execute("SELECT kind, payload_json FROM hosted_room_events"
                                  " WHERE room_id = ? AND event_id = ?", (room, event)).fetchone()
            if replay:
                payload = json.loads(replay[1])
                if (replay[0] != "room.members_changed" or payload.get("expected_revision") != observed.revision
                        or payload.get("members") != json.loads(seats)):
                    raise Refused("This edit identifier was already used for another change.")
                return group
            if group.local and group.version == observed and group.members == members:
                return group
            _require_idle(conn, group, observed)
            _check_seats(conn, group, members)
            change = compact({"previous_members": json.loads(row["members_json"]), "members": json.loads(seats),
                              "expected_revision": group.revision})
            append(conn, room, self.authority, event, "room.members_changed", CONTROL, change, time.time())
            conn.execute("UPDATE hosted_rooms SET members_json = ?, revision = revision + 1 WHERE room_id = ?",
                         (seats, room))
            return _group(self._read(conn, room))
        return self.db.write(write)

    def disband(self, observed: GroupVersion) -> None:
        room = observed.room_id

        def write(conn: sqlite3.Connection) -> None:
            # A lost acknowledgement can be retried only by this owner on this authority.
            if conn.execute("SELECT 1 FROM hosted_rooms r JOIN state_meta m ON m.key = ? || r.room_id"
                            " WHERE r.room_id = ? AND r.disbanded_at IS NOT NULL AND r.authority_gateway_id = ?"
                            " AND m.value = ? AND r.authority_epoch = ?",
                            (OWNER_PREFIX, room, self.authority, self.owner, observed.epoch)).fetchone():
                return
            group = _group(self._read(conn, room))
            _require_idle(conn, group, observed)
            now = time.time()
            append(conn, room, self.authority, "system:room-disbanded", "room.disbanded", CONTROL,
                   compact({"room_id": room}), now)
            conn.execute("UPDATE hosted_rooms SET disbanded_at = ?, revision = revision + 1 WHERE room_id = ?",
                         (now, room))
            conn.execute("INSERT INTO hosted_room_retired_ids(room_id, retired_at) VALUES (?, ?)", (room, now))
            try:
                room_links.retire(conn, room, epoch_seconds(now), self.grant_expiry)
            except room_links.LinksFull:
                raise Refused("Too many grants wait to be given back to other computers. Try again later.") from None
        self.db.write(write)

    # Replication (main gateway/hosted_room_replicas.py): another gateway keeps a copy; takeover is fenced by epoch.

    def replica_page(self, room: RoomId, after: int, limit: int) -> ReplicaPage:
        """This gateway's log of a group it hosts, verbatim after *after*, for a replica elsewhere."""
        def read(conn: sqlite3.Connection) -> ReplicaPage:
            conn.execute("BEGIN")
            try:
                self._read(conn, room)
                found = room_replicas.page(conn, room, after, limit)
            finally:
                conn.execute("ROLLBACK")
            if found is None:
                raise Refused("This group is unavailable on this gateway.")
            return found
        return self.db.read(read)

    def replicate(self, page: ReplicaPage) -> Ingested:
        if not _IDENTIFIER.fullmatch(page.room_id) or not page.name.strip():
            raise room_replicas.ReplicaRefused("invalid_page", "Invalid group identifier or name.")
        return self.db.write(lambda conn: room_replicas.ingest(conn, page, epoch_seconds(time.time())))

    def replica(self, room: RoomId) -> ReplicaState | None:
        return self.db.write(lambda conn: room_replicas.state(conn, room))

    def promote(self, room: RoomId, reason: str) -> Promoted:
        """Continue a replicated group here at the next epoch; the caller confirmed its host can no longer commit."""
        return self.db.write(lambda conn: room_replicas.promote(
            conn, room, local=self.authority, owner_key=OWNER_PREFIX + room, owner=self.owner, reason=reason,
            now=epoch_seconds(time.time())))

    def demote(self, room: RoomId, observed: Authority) -> Demoted:
        return self.db.write(lambda conn: room_replicas.demote(
            conn, room, observed=observed, local=self.authority, now=epoch_seconds(time.time())))

    def owed_revokes(self) -> tuple[OwedRevoke, ...]:
        return self.db.write(lambda conn: room_links.due(conn, epoch_seconds(time.time())))

    def revoke_settled(self, owed: OwedRevoke, *, paid: bool) -> None:
        if paid:
            self.db.write(lambda conn: room_links.paid(conn, owed))
        else:
            self.db.write(lambda conn: room_links.unpaid(conn, owed, epoch_seconds(time.time())))

    def history(self, room: RoomId, after: int, epoch: int) -> tuple[Group, tuple[GroupEvent, ...], tuple[str, ...]]:
        def read(conn: sqlite3.Connection) -> tuple[Group, tuple[GroupEvent, ...], tuple[str, ...]]:
            # Another gateway process may append between SELECTs. A page and its pending work share one snapshot.
            conn.execute("BEGIN")
            try:
                group = _group(self._read(conn, room))
                cursor = after if epoch == group.epoch else 0
                rows = _rows(conn).execute("SELECT * FROM hosted_room_events WHERE room_id = ? AND seq > ?"
                                           " ORDER BY seq LIMIT 100", (room, cursor))
                return group, tuple(_event(row) for row in rows), _pending(conn, room)
            finally:
                conn.execute("ROLLBACK")
        return self.db.read(read)

    def attachment(self, room: RoomId, epoch: int, event: str, ident: str) -> PublishedFile:
        def read(conn: sqlite3.Connection) -> PublishedFile:
            conn.execute("BEGIN")
            try:
                if self._read(conn, room)["authority_epoch"] == epoch:
                    file = published(conn, self.db.path.parent, room, event, ident)
                    if file is not None:
                        return file
                raise Refused("This file is unavailable in the current group.")
            finally:
                conn.execute("ROLLBACK")
        return self.db.read(read)

    def post(self, room: RoomId, epoch: int, revision: int, request: str, text: str,
             files: tuple[str, ...] = ()) -> tuple[int, bool]:
        """Admit a message once, with the files uploaded for it (main: text or files, or both)."""
        text = text.strip()
        if (not text and not files) or len(text.encode()) > MAX_TEXT_BYTES or not _IDENTIFIER.fullmatch(request):
            raise Refused("A group message needs a unique identifier and up to 64 KiB of text.")
        event = "user-" + hashlib.sha256(request.encode()).hexdigest()[:40]
        actor = compact({"kind": "user", "id": self.owner, "display_name": "You"})

        def write(conn: sqlite3.Connection) -> tuple[int, bool]:
            group = _group(self._read(conn, room))
            if group.epoch != epoch or group.revision != revision:
                raise Refused("Group details changed. Refresh before sending.")
            if not group.local:
                raise Refused("This group has a member this gateway cannot reach.")
            roster(group.members)
            now = time.time()
            try:
                bound = room_files.commit(conn, room, event, files, tuple(m.member_id for m in group.members), now)
            except room_files.FileRefused as error:
                raise Refused(str(error)) from None
            body = {"text": text, "thread_id": event}
            if bound:
                body["attachments"] = [asdict(item) for item in bound]
            return append(conn, room, self.authority, event, "message.user", actor, compact(body), now)
        return self.db.write(write)

    def sweep(self) -> None:
        """Drop the files whose time is over (abandoned uploads, disbanded rooms after their grace), as main prunes
        at its first use in a process and before every upload."""
        room_files.unlink(self.db.path.parent, self.db.write(lambda conn: room_files.expire(conn, time.time())))

    def upload(self, room: RoomId, upload: str, name: str, mime: str, data: bytes) -> GroupAttachment:
        """Keep one composer file for the next post (an hour, as main)."""
        self.sweep()

        def write(conn: sqlite3.Connection) -> GroupAttachment:
            if not _group(self._read(conn, room)).local:
                raise Refused("This group has a member this gateway cannot reach.")
            try:
                return room_files.stage(conn, self.db.path.parent, room, upload, name, mime, data, time.time())
            except room_files.FileRefused as error:
                raise Refused(str(error)) from None
        return self.db.write(write)

    def file(self, room: RoomId, event: str, attachment: str, member: str) -> bytes:
        """The bytes of a file posted with *event*, for a member who was in the group then."""
        def read(conn: sqlite3.Connection) -> bytes:
            self._read(conn, room)
            try:
                return room_files.read(conn, self.db.path.parent, room, event, attachment, member)
            except (room_files.FileRefused, OSError):
                raise Refused("A file in this message is unavailable.") from None
        return self.db.read(read)

    def pauses(self, group: Group) -> tuple[GroupPause, ...]:
        return self.db.read(lambda conn: _pauses(conn, group))

    def resolve_pause(self, observed: GroupVersion, discussion: str,
                      action: Literal["continue", "stop"]) -> tuple[int, bool]:
        room = observed.room_id
        key = compact((room, observed.epoch, observed.latest, discussion, action))
        event = "decision-" + hashlib.sha256(key.encode()).hexdigest()[:40]

        def write(conn: sqlite3.Connection) -> tuple[int, bool]:
            group = _group(self._read(conn, room))
            if group.epoch != observed.epoch:
                raise Refused("Group authority changed. Refresh first.")
            previous = conn.execute("SELECT seq FROM hosted_room_events WHERE room_id=? AND event_id=?",
                                    (room, event)).fetchone()
            if previous:
                return previous[0], True
            _require_idle(conn, group, observed)
            pause = next((p for p in _pauses(conn, group) if p.discussion == discussion), None)
            if pause is None or (action == "continue" and not pause.can_continue):
                raise Refused("This discussion cannot be continued.")
            thread, grants = conn.execute(
                "SELECT json_extract(payload_json,'$.thread_id'),"
                " (SELECT count(*) FROM hosted_room_events WHERE room_id=? AND kind='room.continued'"
                " AND json_extract(payload_json,'$.discussion_event_id')=?)"
                " FROM hosted_room_events WHERE room_id=? AND seq=?",
                (room, discussion, room, pause.seq)).fetchone()
            fields = {"discussion_event_id": discussion, "thread_id": thread}
            if action == "continue":
                kind = "room.continued"
                payload = compact({**fields, "grant": grants + 1})
                conn.execute("INSERT INTO state_meta(key,value) VALUES(?,json_array(?))",
                             (QUEUE_PREFIX + room, discussion))
            else:
                kind = "room.activity"
                payload = compact({**fields, "status": "settled", "reason_code": "stopped"})
            return append(conn, room, self.authority, event, kind,
                          compact({"kind": "gateway", "id": self.authority}), payload, time.time())
        return self.db.write(write)

    def pending(self, room: RoomId) -> tuple[str, ...]:
        def read(conn: sqlite3.Connection) -> tuple[str, ...]:
            self._read(conn, room)
            return _pending(conn, room)
        return self.db.read(read)

    def active(self) -> tuple[RoomId, ...]:
        def read(conn: sqlite3.Connection) -> tuple[RoomId, ...]:
            return tuple(RoomId(row[0]) for row in conn.execute(
                "SELECT r.room_id FROM hosted_rooms r JOIN state_meta p ON p.key = ? || r.room_id"
                " JOIN state_meta m ON m.key = ? || r.room_id WHERE r.disbanded_at IS NULL"
                " AND r.authority_gateway_id = ? AND m.value = ? ORDER BY r.updated_at",
                (QUEUE_PREFIX, OWNER_PREFIX, self.authority, self.owner)))
        return self.db.read(read)

    def _next(self, conn: sqlite3.Connection, room: RoomId) -> Discussion | Routing | _Bound | None:
        turn = self._plan(conn, room)
        if isinstance(turn, (Discussion, Routing)):
            attempt = _attempts(conn, room).get(turn.request, 1)
            held = _holds(conn, room, turn.request, attempt) > _reopened(conn, room).get(f"{turn.request}:{attempt}", 0)
            if attempt != 1 or held:
                return replace(turn, attempt=attempt, held=held)
        return turn

    def _plan(self, conn: sqlite3.Connection, room: RoomId) -> Discussion | Routing | _Bound | None:
        group = _group(self._read(conn, room))
        queue = _pending(conn, room)
        if not queue or not group.local:
            return None
        row = _rows(conn).execute("SELECT * FROM hosted_room_events WHERE room_id = ? AND event_id = ?",
                                  (room, queue[0])).fetchone()
        if row is None or row["authority_epoch"] != group.epoch:
            return None
        post = _event(row)
        # Continue uses the routing decision, purpose and shared notes in force when the user posted.
        saved = conn.execute("SELECT payload_json FROM hosted_room_events WHERE room_id=? AND seq<?"
                             " AND kind='room.context_set' ORDER BY seq DESC LIMIT 1", (room, post.seq)).fetchone()
        group = replace(group, settings=_settings(saved[0] if saved else None))
        thread = json.loads(row["payload_json"])["thread_id"]
        results = _rows(conn).execute(
            "SELECT * FROM hosted_room_events WHERE room_id = ? AND seq > ? AND authority_epoch = ?"
            " AND json_extract(payload_json,'$.discussion_event_id') = ? ORDER BY seq",
            (room, post.seq, group.epoch, post.event_id)).fetchall()
        context = (post, *(_event(item) for item in results if item["kind"] == "message.member"))
        selected = addressed(group, post.text, default_all=False)
        if not selected and group.settings.routing != "everyone" and post.author == self.owner:
            decision = next((json.loads(result["payload_json"]) for result in results
                             if result["kind"] in {"room.assignment", "room.routed"}), None)
            if decision is None:
                lead = None
                if group.settings.routing == "lead":
                    lead = next((m for m in group.members if m.member_id == group.settings.lead_member_id), None)
                    if lead is None:
                        raise Refused("Choose a current member to lead this group.")
                return Routing(group, post, thread, context, lead)
            if not decision.get("everyone"):
                selected = tuple(m for m in group.members if m.member_id in decision["member_ids"])
                if not selected:
                    raise Refused("This assignment no longer names a group member.")
        return _respond(group, post, thread, context, selected or group.members, results, self.limits)

    def _pause(self, conn: sqlite3.Connection, room: RoomId, bound: _Bound) -> None:
        append(conn, room, self.authority, f"bound-{bound.discussion}-{bound.grants}", "room.activity",
               compact({"kind": "gateway", "id": self.authority}),
               compact({"discussion_event_id": bound.discussion, "thread_id": bound.thread,
                        "status": "bounded", "reason_code": bound.reason}), time.time())
        _advance(conn, room)

    def peek(self, room: RoomId) -> Discussion | Routing | None:
        """The turn the room waits on now, read only (a discussion over its limits is None)."""
        def read(conn: sqlite3.Connection) -> Discussion | Routing | None:
            turn = self._next(conn, room)
            return turn if isinstance(turn, (Discussion, Routing)) else None
        return self.db.read(read)

    def _held(self, conn: sqlite3.Connection, room: RoomId, task: str, attempt: int) -> Discussion | Routing:
        current = self._next(conn, room)
        if not isinstance(current, (Discussion, Routing)) or (current.request, current.attempt) != (task, attempt) \
                or not current.held:
            raise Refused("This turn is no longer waiting. Refresh the group.")
        return current

    def defer(self, turn: Discussion | Routing) -> bool:
        """Hold the room on *turn*: its member's run ended with the gateway and nobody knows what it did.
        Nothing runs in the room until the user retries or discards it (main's deferred attempt)."""
        room = turn.group.room_id

        def write(conn: sqlite3.Connection) -> bool:
            current = self._next(conn, room)
            if not isinstance(current, (Discussion, Routing)) or (current.request, current.attempt) != (
                    turn.request, turn.attempt) or current.held:
                return False
            payload = {**_coordinates(turn), "seen_through_seq": turn.context[-1].seq,
                       "execution_generation": turn.attempt, "reason": UNAVAILABLE}
            again = _holds(conn, room, turn.request, turn.attempt)   # held again after a reopen
            append(conn, room, self.authority, f"defer-{turn.run_request}" + (f"-{again + 1}" if again else ""),
                   "turn.deferred",
                   compact({"kind": "gateway", "id": self.authority}), compact(payload), time.time())
            return True
        return self.db.write(write)

    def retry(self, room: RoomId, task: str, attempt: int) -> Discussion | Routing:
        """Run a held turn again as a new attempt (a new request in the member's registry, never a resend)."""
        def write(conn: sqlite3.Connection) -> Discussion | Routing:
            current = self._held(conn, room, task, attempt)
            attempts = {**_attempts(conn, room), task: attempt + 1}
            conn.execute("INSERT INTO state_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET"
                         " value = excluded.value", (ATTEMPT_PREFIX + room, compact(attempts)))
            return replace(current, attempt=attempt + 1, held=False)
        return self.db.write(write)

    def reopen(self, room: RoomId, task: str, attempt: int) -> Discussion | Routing:
        """Run a held turn again at its own attempt (main's Retry of a deferred peer turn, `reopen_deferred_task`): the
        member's gateway may already run that attempt, so the driver finds it again under the same key, or admits it
        under that key, and never starts a second one."""
        def write(conn: sqlite3.Connection) -> Discussion | Routing:
            current = self._held(conn, room, task, attempt)
            reopened = {**_reopened(conn, room), f"{task}:{attempt}": _holds(conn, room, task, attempt)}
            conn.execute("INSERT INTO state_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET"
                         " value = excluded.value", (REOPEN_PREFIX + room, compact(reopened)))
            return replace(current, held=False)
        return self.db.write(write)

    def discard(self, room: RoomId, task: str, attempt: int) -> bool:
        """End a held turn without its answer. A member's peers continue the discussion; a held router
        counts as one that did not answer."""
        turn = self.db.read(lambda conn: self._held(conn, room, task, attempt))
        if isinstance(turn, Routing):
            return self.finish(turn, error="discarded")
        return self.finish(turn, discarded=True)

    def next_turn(self, room: RoomId) -> Discussion | Routing | None:
        def plan(conn: sqlite3.Connection) -> Discussion | Routing | _Bound | None:
            turn = self._next(conn, room)
            if isinstance(turn, _Bound):
                # A lower limit may take effect on restart before the next member speaks.
                self._pause(conn, room, turn)
            return turn
        turn = self.db.write(plan)
        if isinstance(turn, _Bound):
            self.paused(room)
            return None
        return turn

    def claim_router(self, turn: Routing) -> Routing | None:
        """Reserve a paid auto-routing call across gateway processes, without holding a write lock during it."""
        if turn.lead is not None:
            raise ValueError("Lead requests use their conversation receipt.")
        room = turn.group.room_id

        def write(conn: sqlite3.Connection) -> Routing | None:
            current = self._next(conn, room)
            if not isinstance(current, Routing) or current.request != turn.request:
                return None
            conn.execute(_ROUTER_CLAIMS)
            owner = uuid.uuid4().hex
            now = time.time()
            won = conn.execute(
                "INSERT INTO hosted_room_router_claims(room_id, discussion_event_id, owner, expires_at)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(room_id, discussion_event_id) DO UPDATE SET"
                " owner = excluded.owner, expires_at = excluded.expires_at WHERE expires_at <= ?",
                (room, turn.post.event_id, owner, now + _ROUTER_LEASE_SECONDS, now))
            return replace(turn, claim=owner) if won.rowcount else None
        return self.db.write(write)

    def finish(self, turn: Discussion | Routing, *, text: str = "", error: str = "",
               cancelled: bool = False, discarded: bool = False) -> bool:
        """Publish the reply and its terminal record together, only while this seat still owns the turn."""
        room = turn.group.room_id

        def write(conn: sqlite3.Connection) -> bool:
            current = self._next(conn, room)
            if not isinstance(current, (Routing, Discussion)) or (current.request, current.attempt) != (
                    turn.request, turn.attempt) or current.held != turn.held:
                return False
            if isinstance(turn, Routing):
                if turn.lead is None and not _release_router(conn, turn, cancelled):
                    return False
                if cancelled:
                    kind = "turn.cancelled"
                    body = compact({**_coordinates(turn), "reason": STOPPED})
                    _advance(conn, room)
                else:
                    kind, body = turn.decision("" if error else text)
                append(conn, room, self.authority, "end-" + turn.request, kind,
                       compact({"kind": "gateway", "id": self.authority}), body, time.time())
                return True
            member = turn.member
            coords = _coordinates(turn)
            now = time.time()
            payload: dict[str, object] = {**coords, "seen_through_seq": turn.context[-1].seq}
            if discarded:
                kind = "turn.cancelled"
                payload["reason"] = DISCARDED
            elif cancelled:
                kind = "turn.cancelled"
                payload["reason"] = STOPPED
            elif error:
                kind = "turn.failed"
                payload["error"] = error
            else:
                kind = "turn.settled"
                output = text.strip().encode()[:MAX_TEXT_BYTES].decode("utf-8", "ignore")
                passed = not output or re.fullmatch(r"\(?\s*pass\s*\)?\.?", output, re.I) is not None
                message = None if passed else "reply-" + turn.request
                if message:
                    actor = compact({"kind": "member", "id": member.member_id, "profile": member.profile,
                                     "display_name": member.display_name or member.handle})
                    append(conn, room, self.authority, message, "message.member", actor,
                           compact({**coords, "text": output}), now)
                payload.update(message_event_id=message, passed=passed)
            append(conn, room, self.authority, "end-" + turn.request, kind,
                   compact({"kind": "gateway", "id": self.authority}), compact(payload), now)
            if cancelled or error:
                _advance(conn, room)
            else:
                following = self._next(conn, room)
                if isinstance(following, _Bound):
                    self._pause(conn, room, following)
                elif following is None:
                    _advance(conn, room)
            return True
        return self.db.write(write)


def _coordinates(turn: Discussion | Routing) -> dict[str, object]:
    """A turn's fields in its log events (main's turn coordinates)."""
    if isinstance(turn, Routing):
        return {"discussion_event_id": turn.post.event_id, "thread_id": turn.thread, "task_id": turn.request}
    return {"discussion_event_id": turn.post.event_id, "member_id": turn.member.member_id, "member_index": turn.index,
            "round_index": turn.round_index, "thread_id": turn.thread, "task_id": turn.request,
            "turn_id": turn.request}


def _release_router(conn: sqlite3.Connection, turn: Routing, cancelled: bool) -> bool:
    key = turn.group.room_id, turn.post.event_id
    delete = "DELETE FROM hosted_room_router_claims WHERE room_id = ? AND discussion_event_id = ?"
    if cancelled:
        # Stop can precede the first claim. It must also invalidate an in-flight answer.
        conn.execute(_ROUTER_CLAIMS)
        conn.execute(delete, key)
        return True
    if turn.claim is None:
        return False
    return conn.execute(delete + " AND owner = ? AND expires_at > ?", (*key, turn.claim, time.time())).rowcount == 1


def _advance(conn: sqlite3.Connection, room: RoomId) -> None:
    rest = _pending(conn, room)[1:]
    if rest:
        conn.execute("UPDATE state_meta SET value = ? WHERE key = ?", (compact(rest), QUEUE_PREFIX + room))
    else:
        conn.execute("DELETE FROM state_meta WHERE key IN (?, ?, ?)",
                     (QUEUE_PREFIX + room, ATTEMPT_PREFIX + room, REOPEN_PREFIX + room))
