"""The wire values of a group's live turn: who answers now, and a turn that waits on the user after a
restart (main's `groups.state` member activity and its Retry/Discard pending actions).

A turn is named by its task (stable in the room log) and its attempt (a Retry is a new attempt), so a
Retry or Discard of an older attempt is refused, never applied to the next one.
"""

from dataclasses import dataclass
from typing import Literal

from hermes.rpc.types import ApprovalPrompt, LiveState, PromptId
from hermes.store.rooms import Discussion, RoomId, Routing

type GroupDecision = Literal["once", "deny"]
"""What a group approval offers (main's room approvals: Allow once or Deny, never a lasting grant)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupApproval:
    """A member's tool call waiting for the user's permission."""

    prompt: PromptId
    title: str
    detail: str
    """What will run, e.g. the command line."""
    choices: tuple[GroupDecision, ...]
    expires_at: float | None = None

    @classmethod
    def of(cls, prompt: ApprovalPrompt) -> GroupApproval:
        choices = tuple(c for c in ("once", "deny") if c in prompt.choices)
        return cls(prompt=prompt.id, title=prompt.title, detail=prompt.detail, choices=choices,
                   expires_at=prompt.expires_at)


@dataclass(frozen=True, slots=True, kw_only=True)
class MemberAnswering:
    """The member's conversation runs this attempt now."""

    started_at: float
    tool: str | None = None
    """The tool it runs now, as its line shows it."""
    approvals: tuple[GroupApproval, ...] = ()

    @classmethod
    def of(cls, live: LiveState, request: str) -> MemberAnswering | None:
        running = live.turn
        if running is None or running.request != request:
            return None   # it answers something else first
        tools = [t for t in running.tools if t.status == "running"]
        return cls(started_at=running.started_at, tool=(tools[-1].preview or tools[-1].name) if tools else None,
                   approvals=tuple(GroupApproval.of(p) for p in live.prompts
                                   if isinstance(p, ApprovalPrompt) and p.turn == running.id))


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupActivity:
    task: str
    attempt: int
    discussion: str
    member: str | None
    """The answering member's profile; None while the automatic router chooses who answers."""
    round_index: int = 0
    held: bool = False
    """The gateway stopped during this turn and its outcome is unknown: Retry or Discard."""
    answering: MemberAnswering | None = None
    """None until the member has begun."""

    @classmethod
    def of(cls, turn: Discussion | Routing, live: LiveState | None = None) -> GroupActivity:
        """*live*: the member conversation's state while this attempt runs in it."""
        if isinstance(turn, Routing):
            member, round_index = (turn.lead.profile if turn.lead else None), 0
        else:
            member, round_index = turn.member.profile, turn.round_index
        return cls(task=turn.request, attempt=turn.attempt, discussion=turn.post.event_id, member=member,
                   round_index=round_index, held=turn.held,
                   answering=MemberAnswering.of(live, turn.run_request) if live is not None else None)


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupTurn:
    room_id: RoomId
    task: str
    attempt: int


@dataclass(frozen=True, slots=True, kw_only=True)
class UploadGroupFile:
    room_id: RoomId
    upload_id: str
    """The client's id for this file: a retried upload of the same bytes is the same file."""
    name: str
    mime: str
    data: str
    """Base64 of the file's bytes (at most 15 MB)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ApproveGroupTurn:
    room_id: RoomId
    task: str
    attempt: int
    prompt: PromptId
    decision: GroupDecision


@dataclass(frozen=True, slots=True, kw_only=True)
class RoomLinkOn:
    """A group chat hosted on another install can seat this profile's agent (main's `room_link`, enabled)."""

    enabled: Literal[True] = True
    profile: str
    catalog: str
    """What this gateway offers a room, as the canonical JSON its digest seals."""
    endpoint_url: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RoomLinkOff:
    """Why it cannot: this gateway needs its API server (a room reaches the member there), its grant secret, a profile
    whose approvals are on, and an endpoint to advertise (`gateway.room_link_url`)."""

    enabled: Literal[False] = False
    reason: Literal["api_server_required", "gateway_roomlink_secret_unavailable", "execution_policy_unsupported",
                    "endpoint_required"]


type RoomLink = RoomLinkOn | RoomLinkOff


@dataclass(frozen=True, slots=True, kw_only=True)
class RoomLinkState:
    link: RoomLink


@dataclass(frozen=True, slots=True, kw_only=True)
class InviteRoomMember:
    """A group on another install asks to seat this profile's agent (main's `groups.peer.invite`): the room, the
    authority hosting it now and the member's id there. The grant starts turns for `ttl_seconds` and the room's home
    may renew it until `status_ttl_seconds` (default: the same)."""

    room_id: str
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: str
    ttl_seconds: float = 3600
    status_ttl_seconds: float | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class RoomMemberGrant:
    grant: str
    """For the room's home (`groups.peer.register` there): this gateway keeps no copy."""
    target_profile: str
    catalog: str
    """The catalog the grant was minted under, as the canonical JSON its digest seals: pass it on unchanged."""
    endpoint_url: str
    expires_at: float
    status_expires_at: float


class NotThisSeat(ValueError):
    """A grant this install signed for another profile or install."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RevokeRoomMember:
    grant: str
