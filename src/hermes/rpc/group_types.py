"""The wire values of a group's live turn: who answers now, what they ask the user, and a turn that
waits on the user after a restart (main's `groups.state` driver status and pending actions).

A turn is named by its task (stable in the room log) and its attempt (a Retry is a new attempt),
so an answer to an older attempt or to a stopped turn is refused, never applied to the next one.
"""

from dataclasses import dataclass
from typing import Literal

from hermes.rpc.types import PromptId
from hermes.store.rooms import RoomId

type GroupDecision = Literal["once", "deny"]
"""What a group approval offers (main's room approvals: Allow once or Deny, never a lasting grant)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupApproval:
    prompt: PromptId
    title: str
    detail: str
    """What will run, e.g. the command line."""
    choices: tuple[GroupDecision, ...]
    expires_at: float | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupActivity:
    member: str
    """The answering member's profile."""
    task: str
    attempt: int
    discussion: str
    round_index: int
    state: Literal["starting", "answering", "held"]
    """`held`: the gateway restarted during this turn and its outcome is unknown. Retry or Discard."""
    started_at: float | None = None
    tool: str | None = None
    """The tool running now, as its line shows it."""
    approvals: tuple[GroupApproval, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupTurn:
    room_id: RoomId
    task: str
    attempt: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ApproveGroupTurn:
    room_id: RoomId
    task: str
    attempt: int
    prompt: PromptId
    decision: GroupDecision


@dataclass(frozen=True, slots=True, kw_only=True)
class GroupCapabilities:
    driver: bool
    """A driver runs member turns here (the gateway hosts groups)."""
    seatable: tuple[str, ...]
    """Profiles this gateway can seat as local members."""
    methods: tuple[str, ...]
    """The group methods this gateway answers."""
