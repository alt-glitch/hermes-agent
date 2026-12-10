"""Hosted Bot Mode rooms: owners, transport bindings, rooms and their event log, peer links and grants, replicas, room drivers, policy checkpoints and attachments.

The hosted-room records live in two stores of one install. ``placement`` (:data:`HostedPlacement`) chooses between them on every verb that acts on those records: ``'profile'`` is the bound profile's own store, where the canonical hosted service keeps them; ``'shared'`` is the install-wide store, found from the bound profile's folder (the install root for a profile under ``<root>/profiles/``, else the profile's own folder), so every profile of one install reaches the same shared records. The owner claims, transport bindings, the two member-session verbs and the two member-home verbs act on the bound profile's store and take no placement; so do the hand-off verbs, which act on the install-wide store (``import_fenced_rooms`` copies from it into the bound profile's store).

The pure validators (identifiers, names, actors, payload bounds, page shapes) run in the gateway before each call; a verb's transaction starts at its first read. ``now=None`` reads the wall clock. Writes are one transaction each (10 s patience); a read is one read context. Errors are the hosted-room error classes below, with their messages and ``reason`` attributes; each joins the core class its condition belongs to, so ``except NotFound`` and ``except ValueError`` both catch a missing room.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any, Literal, Protocol, get_args, runtime_checkable

from ..authority.vocabulary import OwnerRule
from ..core.errors import Conflict, NotFound, PersistenceError, StoreUnavailable
from ..core.identity import JsonValue

__all__ = [
    "MAX_OWED_REVOKES",
    "MAX_OWED_REVOKES_PER_MEMBER",
    "MAX_OWED_REVOKE_SECONDS",
    "SHOWN_TASK_STATUSES",
    "TASK_STATUSES",
    "TERMINAL_STATUSES",
    "AttachmentConflictError",
    "AttachmentData",
    "AttachmentError",
    "AttachmentIntegrityError",
    "AttachmentNotFoundError",
    "AttachmentQuotaError",
    "AuthorityConflictError",
    "AuthorityHistoryError",
    "AuthoritySupersededError",
    "DriverLease",
    "DriverStateError",
    "DriverValidationError",
    "EventAttachmentConflictError",
    "EventConflictError",
    "EventCursorConflictError",
    "HostedMemberGuard",
    "HostedOwnerClaim",
    "HostedPlacement",
    "HostedRoomError",
    "HostedRoomRefusal",
    "HostedTaskIdentity",
    "InvalidTaskTransitionError",
    "LeaseHeldError",
    "LeaseRelease",
    "OwedRevokesFullError",
    "PolicyProjectionError",
    "PolicySnapshot",
    "RemoteRunIdentity",
    "RemoteRunReceipt",
    "ReplicaEpochRegressionError",
    "ReplicaError",
    "ReplicaGapError",
    "ReplicaPage",
    "RoomChangeRows",
    "RoomConflictError",
    "RoomGrantClaims",
    "RoomHeldGrantsPendingError",
    "RoomHistoryExpiredError",
    "RoomLinkRecord",
    "RoomNotFoundError",
    "RoomProbeUnavailableError",
    "RoomRecovery",
    "RoomStopPendingError",
    "RoomUnavailableError",
    "StaleLeaseError",
    "StaleTaskError",
    "TaskAttempt",
    "TaskConflictError",
    "TaskStatus",
    "TerminalStatus",
    "grant_digest",
    "room_grant_hard_expiry",
]

# The store holding the hosted-room records a verb acts on: the bound profile's own store or the install-wide store.
HostedPlacement = Literal["profile", "shared"]

# Room-driver task statuses.
TaskStatus = Literal["queued", "running", "settled", "failed", "cancelled", "indeterminate", "deferred", "stopping"]
TerminalStatus = Literal["settled", "failed"]
TASK_STATUSES: frozenset[str] = frozenset(get_args(TaskStatus))
TERMINAL_STATUSES: frozenset[str] = frozenset({"settled", "failed", "cancelled"})
# The live tasks a room's status shows one by one (member activity, Retry); the rest are only counted.
SHOWN_TASK_STATUSES: tuple[str, ...] = ("queued", "running", "stopping", "indeterminate", "deferred")

# The shape and length bound of a room-driver identifier.
_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
_MAX_IDENTIFIER_CHARS = 128

# Owed revokes are bounded however many grants a caller hands in: an expiry is read from the grant's unsigned payload, so it is capped at the longest status horizon a member gateway signs; a member keeps at most a few rows; and the table has a ceiling, where expired rows make room first. A grant that finds no room is revoked by the caller at once: only the member's gateway can check a grant's signature, so an owed row's unsigned expiry never counts as covering another grant, nor is a row evicted for one. A revoke that never lands is retried, with capped backoff, until its grant expires: the grant passes at its member's gateway until then.
MAX_OWED_REVOKE_SECONDS = 30 * 24 * 60 * 60
MAX_OWED_REVOKES_PER_MEMBER = 4
MAX_OWED_REVOKES = 512


def grant_digest(grant: str) -> str:
    """The non-secret key an owed revoke is stored and logged under: the grant's SHA-256 hex digest."""
    return hashlib.sha256(grant.encode("utf-8")).hexdigest()


def room_grant_hard_expiry(grant: str, *, now: float | None = None) -> float:
    """When a room grant and every renewal of it are dead (its status horizon), read from its unsigned payload without the secret: the payload's ``status_expires_at``, else its ``expires_at``. An unreadable grant counts as living the longest horizon, ``now`` (the wall clock when None) plus :data:`MAX_OWED_REVOKE_SECONDS`."""
    try:
        encoded, separator, signature = grant.partition(".")
        if not separator:
            raise ValueError("room grant is invalid")
        payload, _ = (base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)) for part in (encoded, signature))
        claims = json.loads(payload.decode("ascii"))
        return float(claims.get("status_expires_at", claims["expires_at"]))
    except (ValueError, KeyError, TypeError, AttributeError):  # base64 and JSON errors are ValueErrors
        return (time.time() if now is None else now) + MAX_OWED_REVOKE_SECONDS


class _OneMessage(Exception):
    """A one-message constructor for an error whose core base takes structured arguments (``NotFound``, ``Conflict``)."""

    def __init__(self, message: str = "") -> None:
        Exception.__init__(self, message)


class HostedRoomError(PersistenceError, ValueError):
    """Base class for invalid or conflicting hosted-room operations."""


class HostedRoomRefusal(PersistenceError):
    """A hosted-room write the stored rows refuse: a room member session whose existing row or title belongs to something else."""


class RoomNotFoundError(_OneMessage, HostedRoomError, NotFound):
    """Raised when a room does not exist or has been disbanded."""


class RoomHistoryExpiredError(RoomNotFoundError):
    """Raised when a retired room remains reserved after history compaction."""

    reason = "room_history_expired"


class RoomConflictError(_OneMessage, HostedRoomError, Conflict):
    """Raised when an idempotency key is reused for different room state."""


class RoomHeldGrantsPendingError(HostedRoomError):
    """Retry Disband after revoking grants received since its last sweep."""

    reason = "room_disbanding_retry"


class RoomStopPendingError(HostedRoomError, RuntimeError):
    """Expected Stop refusal; also a ``RuntimeError`` for direct service callers."""

    reason = "room_stop_pending"


class OwedRevokesFullError(HostedRoomError):
    """No room is left to record an owed revoke, while the grant it names may still pass."""


class RoomProbeUnavailableError(HostedRoomError, StoreUnavailable):
    """Raised when a non-blocking ownership probe cannot read the room store."""


class EventConflictError(_OneMessage, HostedRoomError, Conflict):
    """Raised when an event id is reused with different immutable content."""


class RoomMembershipBusyError(HostedRoomError):
    reason = "room_membership_busy"


class RoomMembershipConflictError(HostedRoomError):
    reason = "room_membership_conflict"


class RoomMembershipIdentityError(HostedRoomError):
    reason = "room_membership_identity"


class RoomMembershipLeadError(HostedRoomError):
    reason = "room_membership_lead"


class RoomMembershipPeerError(HostedRoomError):
    reason = "room_membership_peer"


class EventCursorConflictError(_OneMessage, HostedRoomError, Conflict):
    """Raised when new room events invalidate an uncommitted publication plan."""


class EventAttachmentConflictError(EventCursorConflictError):
    """A publication lost its file commitments; use the same fresh-plan retry."""


class AuthorityConflictError(_OneMessage, HostedRoomError, Conflict):
    """Raised when a stale room authority attempts to mutate hosted state."""

    reason = "authority_conflict"


class AuthoritySupersededError(AuthorityConflictError):
    """Raised when a successful authority claim was later superseded."""


class ReplicaError(HostedRoomError):
    """Base class for invalid or conflicting replica operations."""


class ReplicaGapError(_OneMessage, ReplicaError, Conflict):
    """A page does not start at the replica's next expected sequence."""


class ReplicaEpochRegressionError(_OneMessage, ReplicaError, Conflict):
    """A page or demotion carries an older authority epoch than stored."""


class AuthorityHistoryError(PersistenceError, ValueError):
    """The recorded authority sequence cannot explain the current room; escapes the work-record capture of a driver transition or a remote-run receipt."""


class DriverStateError(PersistenceError, ValueError):
    """Base class for invalid or conflicting driver-state operations."""


class DriverValidationError(DriverStateError):
    """Raised when an identifier, clock, TTL, or payload is invalid."""


class RoomUnavailableError(_OneMessage, DriverStateError, NotFound):
    """Raised when the hosted room does not exist or was disbanded."""


class LeaseHeldError(_OneMessage, DriverStateError, Conflict):
    """Raised when another unexpired driver generation owns the room."""


class StaleLeaseError(_OneMessage, DriverStateError, Conflict):
    """Raised when a lease generation can no longer mutate room state."""


class TaskConflictError(_OneMessage, DriverStateError, Conflict):
    """Raised when an idempotency key is reused for different task state."""


class StaleTaskError(_OneMessage, DriverStateError, Conflict):
    """Raised when an obsolete task attempt or cancellation tries to commit."""


class InvalidTaskTransitionError(_OneMessage, DriverStateError, Conflict):
    """Raised when a requested task transition is not allowed."""


class PolicyProjectionError(PersistenceError, RuntimeError):
    """The policy checkpoint's integrity and bound failures (also a ``RuntimeError``)."""


class AttachmentError(PersistenceError, ValueError):
    """Base class for hosted-room attachment contract failures."""


class AttachmentNotFoundError(_OneMessage, AttachmentError, NotFound):
    """The attachment id is unknown, expired, or unavailable to this caller."""


class AttachmentConflictError(_OneMessage, AttachmentError, Conflict):
    """An idempotency or ownership key was reused with different content."""


class AttachmentQuotaError(AttachmentError):
    """A bounded room or gateway quota would be exceeded."""


class AttachmentIntegrityError(AttachmentError):
    """Canonical blob bytes no longer match their durable metadata."""


def _task_identifier(value: Any, *, label: str) -> str:
    """A room-driver identifier: a stripped string of at most 128 characters matching the identifier pattern."""
    if not isinstance(value, str):
        raise DriverValidationError(f"{label} must be a string")
    value = value.strip()
    if not value or len(value) > _MAX_IDENTIFIER_CHARS or not _IDENTIFIER_RE.fullmatch(value):
        raise DriverValidationError(f"invalid {label}")
    return value


@dataclass(frozen=True, slots=True)
class HostedTaskIdentity:
    """Stable identity for one admitted room turn, each field checked and stripped."""

    room_id: str
    task_id: str
    thread_id: str
    turn_id: str

    def __post_init__(self) -> None:
        for field in ("room_id", "task_id", "thread_id", "turn_id"):
            object.__setattr__(self, field, _task_identifier(getattr(self, field), label=field))


@dataclass(frozen=True, slots=True)
class HostedOwnerClaim:
    """The owner claim ``create_room`` runs first in its transaction: the authority epoch, the claiming actor and the owner rule a stored owner is read by."""

    epoch: int
    actor: str
    rule: OwnerRule | None


@dataclass(frozen=True, slots=True)
class HostedMemberGuard:
    """The hosted member check ``admit(hosted=)`` and ``member_authorized`` run inside their transaction; ``home_current`` is the gateway's answer for the member's home, read before the call."""

    room_id: str
    owner: str
    gateway_id: str
    authority_epoch: int
    member_id: str
    profile: str
    home_current: bool
    task: HostedTaskIdentity | None = None
    generation: int | None = None


@dataclass(frozen=True, slots=True)
class RoomLinkRecord:
    """One ``hosted_room_links`` row, built by the gateway's ``StoredRoomLink.as_record()``; ``grant`` is a secret and stays out of ``repr``."""

    room_id: str
    member_id: str
    target_url: str
    target_profile: str
    grant: str = dataclass_field(repr=False)
    catalog_json: str
    cancellation_scope_id: str
    trace_id: str
    transport_security: str
    status: str
    updated_at: float


@dataclass(frozen=True, slots=True)
class RoomGrantClaims:
    """The claim keys read from a decoded room grant, coerced by the caller."""

    room_id: str
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: str
    target_install_id: str
    target_profile: str
    issued_at: float


@dataclass(frozen=True, slots=True)
class RemoteRunIdentity:
    """The nine identity columns of a remote-run receipt."""

    room_id: str
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: str
    target_install_id: str
    target_profile: str
    task_id: str
    execution_generation: int


@dataclass(frozen=True, slots=True)
class RemoteRunReceipt:
    """One logical peer task attempt bound to its remote run handle: the identity columns plus ``run_id`` and ``session_id``."""

    room_id: str
    home_install_id: str
    authority_gateway_id: str
    authority_epoch: int
    member_id: str
    target_install_id: str
    target_profile: str
    task_id: str
    execution_generation: int
    run_id: str
    session_id: str


@dataclass(frozen=True, slots=True)
class ReplicaPage:
    """A validated replication page: the page authority, its events as received, and ``latest_seq`` when the page carries a non-bool int."""

    authority_gateway_id: str
    authority_epoch: int
    events: tuple[Mapping[str, JsonValue], ...]
    latest_seq: int | None


@dataclass(frozen=True, slots=True)
class DriverLease:
    """A fenced room-driver lease held by one gateway process incarnation."""

    room_id: str
    gateway_id: str
    authority_epoch: int
    process_generation: str
    lease_generation: int
    expires_at: float
    reclaimed: bool = False


@dataclass(frozen=True, slots=True)
class TaskAttempt:
    """The exact running generation authorized to settle one task."""

    identity: HostedTaskIdentity
    lease: DriverLease
    execution_generation: int
    cancel_generation: int


@dataclass(frozen=True, slots=True)
class LeaseRelease:
    """The outcome of ``release_lease``."""

    lease: DriverLease
    idempotent: bool


@dataclass(frozen=True, slots=True)
class RoomRecovery:
    """The queued and indeterminate task identities ``recover_room`` reads, in task order."""

    queued: tuple[HostedTaskIdentity, ...]
    indeterminate: tuple[HostedTaskIdentity, ...]


@dataclass(frozen=True, slots=True, order=True)
class RoomChangeRows:
    """What one live room's log and status read from its store, for a change signature: ``next_seq`` moves on every append and ``revision`` on a rename, membership or authority edit; ``tasks`` holds ``(task_id, status, execution_generation, cancel_generation)`` of the tasks in the asked statuses, sorted, so a Retry that keeps its status still moves it."""

    next_seq: int
    revision: int
    tasks: tuple[tuple[str, str, int, int], ...]


@dataclass(frozen=True, slots=True)
class PolicySnapshot:
    """Bounded active policy input at one durable room-log cursor; watermark keys are ``(thread_id, member_id)``."""

    through_seq: int
    stopped_through_seq: int
    events: tuple[Mapping[str, JsonValue], ...]
    watermarks: Mapping[tuple[str, str], int]


@dataclass(frozen=True, slots=True)
class AttachmentData:
    """Verified canonical bytes plus safe attachment metadata."""

    attachment: Mapping[str, JsonValue]
    data: bytes


