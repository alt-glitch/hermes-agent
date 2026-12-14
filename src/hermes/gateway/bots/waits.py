"""What a Bot Mode agent is waiting on: its open requests to teammates, for the strip above its Bot Chat composer
(main's `bot_delivery.list`: bots/delivery_status.py joined with the target's live state in
gateway/session_teammate_waits.py).

Read-only over the sender's receipts (`hermes.store.bot_deliveries`) and each teammate this gateway serves: the
admission's state in the teammate's ledger and any prompt its turn on this very request has parked on the user.
Nothing here writes, claims, cancels or resends. `Waits` also takes the relay's messages in (`relayed`): with the strip,
the two Bot Mode doors only a running gateway can answer.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.gateway.bots import relayed
from hermes.gateway.bots.door import RELAYED
from hermes.rpc.bot_types import DeliveryState, RelayDeliver, RelayReceipt, TeammateDelivery, WaitingOn
from hermes.rpc.types import ApprovalPrompt, ClarifyPrompt
from hermes.store import bot_deliveries
from hermes.store.admissions import Status

if TYPE_CHECKING:
    from hermes.gateway.bots.lanes import Peers
    from hermes.rpc.host import App
    from hermes.store.bot_deliveries import Delivery, Failure

_PENDING = frozenset({"queued", "claimed", "canonical"})
_FAILED = frozenset({"failed", "cancelled", "ambiguous"})
_ADMISSION_STATES: dict[str, DeliveryState] = {"queued": "queued", "started": "working", "terminal": "claimed"}


def delivery_state(receipt: str, admission: str | None, waiting_on: str | None) -> DeliveryState | None:
    """The strip state of one receipt, or None once it is settled (main's `delivery_status.delivery_state`).

    `claimed` covers the short window where the teammate's turn on the request has ended and the wait has not
    settled it yet."""
    if receipt in _FAILED:
        return "failed"
    if receipt not in _PENDING:
        return None
    if admission == "unknown":
        return "failed"
    if waiting_on and admission == "started":
        # The prompt belongs to the turn running THIS request; one queued behind it is still just queued.
        return "waiting_on_you"
    if admission in _ADMISSION_STATES:
        return _ADMISSION_STATES[admission]
    return "claimed" if receipt == "claimed" else "queued"


def failure_reason(status: str, reason: str, admission: str | None) -> str:
    """A failed row's reason: an unknown outcome says so, since the user must not resend it."""
    if status == "ambiguous" or admission == "unknown":
        return "unknown_outcome"
    if status == "cancelled":
        return reason or "cancelled"
    return reason or "unknown"


@dataclass(frozen=True, slots=True)
class Waits:
    """The strip's rows for *app*'s profile; *peers* reaches the teammates this gateway serves."""

    app: App
    peers: Peers
    cwd: Path
    """Where a Bot Chat this gateway starts for a relayed message works."""

    def deliver(self, envelope: RelayDeliver) -> RelayReceipt:
        """Carry a message from an agent on another connection into one of these Bot Chats (`relayed.deliver`)."""
        receipt = relayed.deliver(self.peers, relayed.Envelope(
            envelope.id, envelope.profile, envelope.message, envelope.from_profile, envelope.from_handle,
            envelope.from_connection), self.cwd, self.app.services.home.path)
        return RelayReceipt(status=receipt.status, delivery_id=receipt.delivery_id,
                            admission_id=RELAYED + receipt.delivery_id if receipt.admitted else "",
                            refused=receipt.refused, reply=receipt.reply,
                            error=receipt.error, reason=receipt.reason)

    def deliveries(self, now: float) -> tuple[TeammateDelivery, ...]:
        # main lists the requests to teammates on this install; one the desktop relays to another connection is not.
        rows = [row for receipt in bot_deliveries.pending(self.app.services.state)
                if not receipt.id.startswith(RELAYED) and (row := self._pending(receipt)) is not None]
        rows += [self._failed(failure) for failure in bot_deliveries.failures(self.app.services.state, now)
                 if not failure.delivery.id.startswith(RELAYED)]
        return tuple(sorted(rows, key=lambda row: row.since, reverse=True))

    def _live(self, receipt: Delivery) -> tuple[str | None, WaitingOn | None]:
        """(the admission's status, the kind of prompt its running turn waits on) in the teammate's own state."""
        target = self.peers(receipt.target)
        if target is None or receipt.target_session is None:
            return None, None
        live = target.services.live
        admission = live.ledger.find(receipt.target_session, receipt.id)
        if admission is None:
            return None, None
        if admission.status is not Status.STARTED:
            return admission.status.value, None
        state = live.streams.state(receipt.target_session)
        if state.turn is None or state.turn.request != receipt.id:
            return admission.status.value, None
        # main lists the kinds sorted and names the first.
        kinds = sorted({p.kind for p in state.prompts
                        if isinstance(p, ApprovalPrompt | ClarifyPrompt) and p.turn == state.turn.id})
        return admission.status.value, (kinds[0] if kinds else None)

    def _pending(self, receipt: Delivery) -> TeammateDelivery | None:
        admission, waiting_on = self._live(receipt)
        state = delivery_state("queued", admission, waiting_on)
        if state is None:
            return None
        return TeammateDelivery(
            delivery_id=receipt.id, target=receipt.target, target_handle=receipt.label.removeprefix("@"),
            state=state, since=receipt.created_at, preview=receipt.preview,
            waiting_on=waiting_on if state == "waiting_on_you" else None,
            reason=failure_reason("failed", "", admission) if state == "failed" else "")

    def _failed(self, failure: Failure) -> TeammateDelivery:
        receipt = failure.delivery
        return TeammateDelivery(
            delivery_id=receipt.id, target=receipt.target, target_handle=receipt.label.removeprefix("@"),
            state="failed", since=failure.at, preview=receipt.preview,
            reason=failure_reason(failure.status, failure.reason, None), error=failure.error[:500])
