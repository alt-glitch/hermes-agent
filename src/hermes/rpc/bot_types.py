"""The wire values of a Bot Mode agent's open requests to its teammates: the "Waiting on teammates" strip above its
Bot Chat composer (main's `bot_delivery.list`, bots/delivery_status.py, gateway/session_teammate_waits.py).

Read-only: nothing here claims, cancels or resends a delivery. An outcome that cannot be known is reported as
`unknown_outcome`, never retried.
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
    reason: str | None = None
    """Set when `state` is `failed`: main's failure reason codes, `unknown_outcome` when the teammate may have acted."""
    error: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TeammateDeliveries:
    sender: str
    """The serving profile: a bot lists only its own requests."""
    deliveries: tuple[TeammateDelivery, ...]
    """Newest first. Answered requests drop off; failed ones stay for a day."""
