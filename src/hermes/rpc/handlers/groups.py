"""Bot groups belong to the connected profile's running gateway."""

import base64
import binascii
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol

from hermes.rpc import methods as m
from hermes.rpc.artifact_files import download_verified
from hermes.rpc.artifacts import ArtifactChunk
from hermes.rpc.group_types import (
    ApproveGroupTurn,
    DemoteRoom,
    GroupActivity,
    GroupDecision,
    GroupTurn,
    InviteRoomMember,
    MemberAnswering,
    NotThisSeat,
    PeerRefused,
    PeerRoute,
    PromoteReplica,
    ReadReplicaPage,
    RegisterRoomMember,
    ReplicaOf,
    RevokeRoomMember,
    RoomLink,
    RoomLinkOff,
    RoomLinkState,
    RoomMemberGrant,
    RoomMemberRegistered,
    UploadGroupFile,
)
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import PromptId
from hermes.store.room_files import MAX_FILE
from hermes.store.room_replicas import (
    Authority,
    Demoted,
    Ingested,
    Promoted,
    ReplicaPage,
    ReplicaRefused,
    ReplicaState,
)
from hermes.store.rooms import Group, GroupAttachment, GroupMember, GroupVersion, Refused, RoomBook, RoomId

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


class GroupHost(Protocol):
    def notify(self) -> None: ...
    def book(self, *, create: bool = False) -> RoomBook | None: ...
    def check_members(self, members: tuple[GroupMember, ...]) -> None: ...
    def answering(self, room: RoomId, task: str, attempt: int) -> MemberAnswering | None: ...
    def approve(self, room: RoomId, task: str, attempt: int, prompt: PromptId,
                decision: GroupDecision) -> bool: ...
    def register_peer(self, book: RoomBook, params: RegisterRoomMember) -> RoomMemberRegistered: ...
    def close_held(self, book: RoomBook, room: RoomId, task: str, attempt: int) -> bool: ...
    def retry_held(self, book: RoomBook, room: RoomId, task: str, attempt: int) -> None: ...
    def peer_routes(self, book: RoomBook, group: Group) -> tuple[PeerRoute, ...]: ...


class RoomLinkHost(Protocol):
    """The member side of a group hosted on another install: only a gateway with its API server can seat its agent
    there, since the room reaches the member through it."""

    def link(self) -> RoomLink: ...
    def invite(self, params: InviteRoomMember) -> RoomMemberGrant: ...
    def revoke(self, grant: str) -> None: ...


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.GROUPS_SEND)(send)
    handlers.add(m.GROUPS_STOP)(stop)
    handlers.add(m.GROUPS_RESOLVE)(resolve_pause)
    handlers.add(m.GROUPS_LIST)(groups)
    handlers.add(m.GROUPS_CREATE)(create)
    handlers.add(m.GROUPS_RENAME)(rename)
    handlers.add(m.GROUPS_MEMBERS)(replace_members)
    handlers.add(m.GROUPS_SETTINGS)(configure)
    handlers.add(m.GROUPS_DISBAND)(disband)
    handlers.add(m.GROUPS_LOG)(history)
    handlers.add(m.GROUPS_DOWNLOAD)(download)
    handlers.add(m.GROUPS_RETRY)(retry)
    handlers.add(m.GROUPS_DISCARD)(discard)
    handlers.add(m.GROUPS_APPROVE)(approve)
    handlers.add(m.GROUPS_UPLOAD)(upload)
    handlers.add(m.GROUPS_ROOM_LINK)(room_link)
    handlers.add(m.GROUPS_PEER_INVITE)(peer_invite)
    handlers.add(m.GROUPS_PEER_REVOKE)(peer_revoke)
    handlers.add(m.GROUPS_PEER_REGISTER)(peer_register)
    handlers.add(m.GROUPS_PAGE)(replica_page)
    handlers.add(m.GROUPS_REPLICATE)(replicate)
    handlers.add(m.GROUPS_REPLICA_STATE)(replica_state)
    handlers.add(m.GROUPS_PROMOTE)(promote)
    handlers.add(m.GROUPS_DEMOTE)(demote)


@contextmanager
def _access(call: Call[Services], *, create: bool = False) -> Generator[tuple[GroupHost, RoomBook]]:
    host = call.services.groups
    if host is None:
        raise Fail("unsupported", "Connect to a running gateway to use Group Chat.")
    try:
        book = host.book(create=create)
        if book is None:
            raise Fail("not_found", "This gateway has no groups.")
        yield host, book
    except Refused as exc:
        raise Fail("conflict", str(exc)) from exc


def groups(call: Call[Services], params: m.Empty) -> m.Groups:
    host = call.services.groups
    book = host.book() if host else None
    return m.Groups(groups=book.groups() if book else ())


def create(call: Call[Services], params: m.CreateGroup) -> Group:
    with _access(call, create=True) as (host, book):
        host.check_members(params.members)
        created = book.create(params.room_id, params.name, params.members)
        host.notify()   # every client's list and open pages read again (main's groups.changed)
        return created


def rename(call: Call[Services], params: m.RenameGroup) -> Group:
    with _access(call) as (host, book):
        renamed = book.rename(params.room_id, params.revision, params.name)
        host.notify()
        return renamed


def replace_members(call: Call[Services], params: m.EditGroupMembers) -> Group:
    with _access(call) as (host, book):
        host.check_members(params.members)
        edited = book.replace_members(params.observed, params.request, params.members)
        host.notify()
        return edited


def configure(call: Call[Services], params: m.EditGroupSettings) -> Group:
    with _access(call) as (host, book):
        configured = book.configure(params.observed, params.request, params.settings)
        host.notify()
        return configured


def disband(call: Call[Services], params: GroupVersion) -> m.Ok:
    with _access(call) as (host, book):
        book.disband(params)
        host.notify()   # the driver gives back the grants of members on other computers now
        return m.Ok()


def history(call: Call[Services], params: m.ReadGroup) -> m.GroupLog:
    if params.after < 0 or params.epoch < 0:
        raise Fail("invalid_params", "The group cursor cannot be negative.")
    with _access(call) as (host, book):
        group, events, pending = book.history(params.room_id, params.after, params.epoch)
        try:
            turn = book.peek(params.room_id) if pending else None
        except Refused:
            turn = None   # the history still reads when the turn cannot be planned (a lead no longer seated)
        activity = None
        if turn is not None:
            activity = GroupActivity.of(turn, host.answering(params.room_id, turn.request, turn.attempt))
        return m.GroupLog(group=group, events=events, pending=pending, pauses=book.pauses(group),
                          activity=activity, peers=host.peer_routes(book, group))


def download(call: Call[Services], params: m.DownloadGroupAttachment) -> ArtifactChunk:
    entry = params.attachment
    if not entry.valid() or not 0 <= params.offset < entry.size or (params.offset == 0) != (params.version is None):
        raise Fail("invalid_params", "Invalid attachment range or version.")
    key = (params.room_id, params.epoch, params.event_id, entry.attachment_id)
    with _access(call) as (_, book):
        before = book.attachment(*key)
        if entry != before.entry or (params.offset and params.version != before.sha256):
            raise Fail("conflict", "The group attachment changed.")
        block = download_verified(before.path, entry.size, before.sha256, params.offset)
    # No database lock spans disk I/O. Recheck live authority and publication even for the last block.
    with _access(call) as (_, book):
        if book.attachment(*key) != before:
            raise Fail("conflict", "The group attachment changed.")
    return block


def resolve_pause(call: Call[Services], params: m.ResolveGroupPause) -> m.PostedGroup:
    with _access(call) as (host, book):
        seq, duplicate = book.resolve_pause(params.observed, params.discussion, params.action)
        host.notify()
        return m.PostedGroup(seq=seq, duplicate=duplicate)


def send(call: Call[Services], params: m.GroupPost) -> m.PostedGroup:
    with _access(call) as (host, book):
        seq, duplicate = book.post(params.room_id, params.epoch, params.revision, params.request, params.text,
                                   params.files)
        host.notify()
        return m.PostedGroup(seq=seq, duplicate=duplicate)


def stop(call: Call[Services], params: m.StopGroup) -> m.Ok:
    with _access(call) as (host, book):
        turn = book.next_turn(params.room_id)
        if turn is None or turn.post.event_id != params.discussion or turn.group.epoch != params.epoch:
            raise Fail("conflict", "The observed discussion has already ended.")
        if turn.held:
            # Best effort: Stop always ends the discussion here, even when a member's computer cannot be reached.
            host.close_held(book, params.room_id, turn.request, turn.attempt)
        if not book.finish(turn, cancelled=True):
            raise Fail("conflict", "The active agent changed. Refresh and try again.")
        host.notify()
        return m.Ok()


def retry(call: Call[Services], params: GroupTurn) -> m.Ok:
    with _access(call) as (host, book):
        try:
            host.retry_held(book, params.room_id, params.task, params.attempt)
        except PeerRefused as refused:   # main's refusal reasons; the turn stays held
            code = "busy" if refused.reason == "peer_unreachable" else "conflict"
            raise Fail(code, str(refused), reason=refused.reason) from refused
        host.notify()
        return m.Ok()


def discard(call: Call[Services], params: GroupTurn) -> m.Ok:
    with _access(call) as (host, book):
        if not host.close_held(book, params.room_id, params.task, params.attempt):
            raise Fail("conflict", "The agent's computer did not confirm the turn will not run. Try again.")
        if not book.discard(params.room_id, params.task, params.attempt):
            raise Fail("conflict", "This turn is no longer waiting. Refresh the group.")
        host.notify()
        return m.Ok()



def approve(call: Call[Services], params: ApproveGroupTurn) -> m.Ok:
    """main's room approvals: once or deny, only for the exact attempt and prompt the user saw."""
    with _access(call) as (host, book):
        turn = book.peek(params.room_id)
        if turn is None or (turn.request, turn.attempt) != (params.task, params.attempt) or not host.approve(
                params.room_id, params.task, params.attempt, params.prompt, params.decision):
            raise Fail("conflict", "This approval is no longer pending. Refresh the group.")
        return m.Ok()


def upload(call: Call[Services], params: UploadGroupFile) -> GroupAttachment:
    if len(params.data) > (MAX_FILE + 2) // 3 * 4:
        raise Fail("invalid_params", "A file is at most 15 MB.", path="$.data")
    try:
        data = base64.b64decode(params.data, validate=True)
    except (ValueError, binascii.Error):
        raise Fail("invalid_params", "The file is not valid base64.", path="$.data") from None
    with _access(call) as (_, book):
        return book.upload(params.room_id, params.upload_id, params.name, params.mime, data)


_NO_LINK = "Seating this agent in a group on another computer needs this gateway's API server (API_SERVER_KEY)."


def room_link(call: Call[Services], params: m.Empty) -> RoomLinkState:
    host = call.services.room_link
    return RoomLinkState(link=host.link() if host is not None else RoomLinkOff(reason="api_server_required"))


def peer_invite(call: Call[Services], params: InviteRoomMember) -> RoomMemberGrant:
    """main's `groups.peer.invite` (session_group_peers._invite): the operator lends this profile's agent to a room
    hosted elsewhere; the grant goes to that room's home and is not kept here."""
    host = call.services.room_link
    if host is None:
        raise Fail("unsupported", _NO_LINK, reason="room_link_unavailable")
    if (not all((params.room_id, params.home_install_id, params.authority_gateway_id, params.member_id))
            or not 1 <= params.authority_epoch < 2**63):
        raise Fail("invalid_params", "An invitation names the room, its home and authority, its epoch and the member.",
                   reason="invalid_params")
    link = host.link()
    if isinstance(link, RoomLinkOff):
        raise Fail("unsupported", f"This gateway cannot seat its agent in another computer's group ({link.reason}).",
                   reason="room_link_unavailable")
    try:
        return host.invite(params)
    except (ValueError, OSError, sqlite3.Error) as error:
        raise Fail("invalid_params", str(error), reason="invalid_params") from error


def peer_revoke(call: Call[Services], params: RevokeRoomMember) -> m.Ok:
    """main's `groups.peer.revoke`: fence every grant of the seat this grant names (its room, member and profile)."""
    host = call.services.room_link
    if host is None:
        raise Fail("unsupported", _NO_LINK, reason="room_link_unavailable")
    if not params.grant:
        raise Fail("invalid_params", "Name the grant to take back.", reason="invalid_params")
    try:
        host.revoke(params.grant)
    except NotThisSeat as error:
        raise Fail("invalid_params", str(error), reason="permission_denied") from error
    except ValueError as error:
        raise Fail("invalid_params", "This is not a live grant of this gateway.",
                   reason="invalid_room_grant") from error
    return m.Ok()


def peer_register(call: Call[Services], params: RegisterRoomMember) -> RoomMemberRegistered:
    """main's `groups.peer.register` on the group's home: seat a pinned member with the grant its own gateway minted,
    once that gateway answered for it live. Refusals carry main's reasons."""
    with _access(call) as (host, book):
        try:
            return host.register_peer(book, params)
        except PeerRefused as refused:
            code = "not_found" if refused.reason == "room_not_found" else (
                "busy" if refused.reason == "peer_unreachable" else "conflict")
            raise Fail(code, str(refused), reason=refused.reason) from refused


# Replication (main gateway/hosted_room_replicas.py): a copy of a group hosted elsewhere, and fenced takeover.

@contextmanager
def _replica(call: Call[Services], *, create: bool = False) -> Generator[tuple[GroupHost, RoomBook]]:
    with _access(call, create=create) as (host, book):
        try:
            yield host, book
        except ReplicaRefused as refused:
            missing = refused.reason in ("replica_not_found", "room_not_found")
            kind: m.ErrorKind = "not_found" if missing else "conflict"
            raise Fail(kind, str(refused), reason=refused.reason) from refused


def replica_page(call: Call[Services], params: ReadReplicaPage) -> ReplicaPage:
    if params.after < 0 or not 1 <= params.limit <= 500:
        raise Fail("invalid_params", "A page starts at a sequence of 0 or more and holds 1 to 500 events.")
    with _replica(call) as (_, book):
        return book.replica_page(params.room_id, params.after, params.limit)


def replicate(call: Call[Services], params: ReplicaPage) -> Ingested:
    with _replica(call, create=True) as (host, book):
        ingested = book.replicate(params)
        host.notify()   # an open page of the copy reads the new events
        return ingested


def replica_state(call: Call[Services], params: ReplicaOf) -> ReplicaState:
    with _replica(call, create=True) as (_, book):
        found = book.replica(params.room_id)
        if found is None:
            raise Fail("not_found", "No replica of this group here.", reason="replica_not_found")
        return found


def promote(call: Call[Services], params: PromoteReplica) -> Promoted:
    if not params.confirm:
        raise Fail("invalid_params", "Promotion requires confirm=true: the previous host can no longer commit.",
                   reason="confirmation_required")
    with _replica(call, create=True) as (host, book):
        promoted = book.promote(params.room_id, params.reason)
        host.notify()
        return promoted


def demote(call: Call[Services], params: DemoteRoom) -> Demoted:
    with _replica(call) as (host, book):
        demoted = book.demote(params.room_id, Authority(params.observed_gateway_id, params.observed_epoch))
        host.notify()
        return demoted
