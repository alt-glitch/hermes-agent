"""The wire values of Bot Mode between agents: a sender's open requests to its teammates, the "Waiting on teammates"
strip above its Bot Chat composer (main's `bot_delivery.list`, bots/delivery_status.py,
gateway/session_teammate_waits.py), and the relay that carries a message to an agent on another of the desktop's
connections (main's `bot_relay.*`, tui_gateway/methods_bot_relay.py, bots/relay.py).

The strip is read-only: nothing claims, cancels or resends a delivery, and an outcome that cannot be known is
reported as `unknown_outcome`, never retried.
"""

from dataclasses import dataclass
from typing import Literal

type DeliveryState = Literal["queued", "claimed", "working", "waiting_on_you", "failed"]
"""Where one request stands: waiting in the teammate's chat, held between attempts, its turn running, that turn
parked on a question only the user can answer, or ended without an answer."""

type WaitingOn = Literal["clarify", "approval"]


@dataclass(frozen=True, slots=True, kw_only=True)
class TeammateDelivery:
    delivery_id: str
    target: str
    """The teammate's profile."""
    target_handle: str
    state: DeliveryState
    since: float
    """Seconds since the epoch: when the request was sent, or when it failed."""
    preview: str
    """The message without its signature, at most 140 characters."""
    waiting_on: WaitingOn | None = None
    """Set when `state` is `waiting_on_you`: the kind of its open prompt, `approval` first when both are (main)."""
    reason: str = ""
    """Set when `state` is `failed`: main's failure reason codes, `unknown_outcome` when the teammate may have acted."""
    error: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class TeammateDeliveries:
    sender: str
    """The serving profile: a bot lists only its own requests."""
    deliveries: tuple[TeammateDelivery, ...]
    """Newest first. Answered requests drop off; failed ones stay for a day."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayAgent:
    """An agent on another connection, as the desktop pushes it; a row that is not valid is dropped, not refused."""

    profile: str = ""
    handle: str = ""
    connection_id: str = ""
    connection_label: str = ""
    title: str = ""
    description: str = ""
    online: bool | None = None
    """None: unknown (a message to it is queued anyway)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayRoster:
    agents: tuple[RelayAgent, ...]
    """Every agent on the desktop's OTHER connections; replaces the last roster."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayCount:
    count: int
    """The rows kept."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayEnvelope:
    """One message for the desktop to carry: the same id until its reply lands, so a replay never runs twice."""

    id: str
    created_at: int
    from_profile: str
    from_handle: str
    target_connection: str
    target_profile: str
    target_handle: str
    message: str
    canonical_delivery_v1: bool = True


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayEnvelopes:
    envelopes: tuple[RelayEnvelope, ...]
    """Oldest first: two messages to one agent arrive in the order they were sent."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayDeliver:
    """Carry envelope `id` into `profile`'s Bot Chat on this gateway, once per id."""

    id: str
    profile: str
    message: str
    from_profile: str = ""
    from_handle: str = ""
    from_connection: str = ""
    """The desktop's id for the sender's connection."""


type RelayStatus = Literal["queued", "claimed", "settled", "failed", "ambiguous"]


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayReceipt:
    """Where the delivery stands. The desktop posts `settled` and `failed` back to the sender and carries the rest
    again at its next drain."""

    status: RelayStatus
    delivery_id: str
    admission_id: str = ""
    """The id the message was admitted under on this gateway; "" when it was refused."""
    refused: bool = False
    """True: nothing was admitted (a terminal `failed`)."""
    reply: str = ""
    """`settled`: the agent's answer."""
    error: str = ""
    reason: str = ""
    """`failed`: main's reason code (bots/failure_reasons.py)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class RelayReply:
    """The answer to envelope `id`, for the sender's wait: the reply text, or the error and its reason code."""

    id: str
    reply: str = ""
    error: str = ""
    reason: str = ""
