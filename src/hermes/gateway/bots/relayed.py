"""The receiving end of Bot Mode's relay: a message an agent on another of the desktop's connections sent to an agent
this gateway serves (main's `bot_relay.deliver`, tui_gateway/methods_bot_relay.py, gateway/session_bot.py `_deliver`).

The desktop carries the envelope here and asks again at every drain until the answer is final; the envelope's id
names one delivery end to end, so the message is admitted into the target's Bot Chat once however often it comes
(`botchat.admit` under `relay:<id>`). Each call answers where the delivery stands: `queued` (admitted, not started),
`claimed` (its turn runs), `settled` with the reply, `failed` with an error and a reason, or `ambiguous` (its turn
was cut by a stop). The desktop writes `settled` and `failed` back to the sender (`bot_relay.reply`).

Deviation from main: a relayed turn that ends cancelled answers `failed` with reason `cancelled`. main answers
`cancelled`, which its desktop never posts back, so the sender waited out its full reply window.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.gateway.bots.botchat import DeliveryId, admit
from hermes.gateway.bots.door import AUTHOR, RELAYED, where
from hermes.rpc.bot_types import RelayStatus
from hermes.store import bot_chat
from hermes.store.admissions import Reused
from hermes.tools.bots import relay
from hermes.tools.bots.roster import NO_REPLY_MARKER, Roster

if TYPE_CHECKING:
    from hermes.gateway.bots.lanes import Peers


class UnknownProfile(LookupError):
    """No agent of that name on this gateway."""


@dataclass(frozen=True, slots=True)
class Envelope:
    """One relayed message as the desktop hands it over; the sender fields name the agent on the other connection."""

    id: str
    profile: str
    message: str
    from_profile: str = ""
    from_handle: str = ""
    from_connection: str = ""


@dataclass(frozen=True, slots=True)
class Receipt:
    status: RelayStatus
    delivery_id: str
    reply: str | None = None
    error: str | None = None
    reason: str | None = None
    refused: bool | None = None


def author(envelope: Envelope) -> str | None:
    """The author record the target's turn reads: a bot on another install (`bot:<connection>/<profile>`, main's
    `delivery_turn_author`), with no hops of its own; None when the envelope names no sender (a person's turn)."""
    profile = envelope.from_profile.strip()
    if not profile:
        return None
    origin = envelope.from_connection.strip()
    reply = NO_REPLY_MARKER not in envelope.message.partition("\n")[0]
    return json.dumps({"id": f"bot:{origin}/{profile}" if origin else f"bot:{profile}", "hops": 0, "reply": reply})


def deliver(peers: Peers, envelope: Envelope, cwd: Path, serving: Path) -> Receipt:
    """Admit *envelope* into its target's Bot Chat unless it was admitted before, then say where it stands. Raises
    `UnknownProfile`, or the registry's refusals when the target cannot take a message now (the desktop carries it
    again at its next drain). *serving*: the home of the profile the desktop called, whose relay roster it keeps."""
    name = envelope.profile
    target = peers("default" if name.lower() == "hermes" else name)
    if target is None:
        raise UnknownProfile(f"no profile '{name}' on this gateway")
    home = target.services.home
    rows = relay.roster(serving)
    # The sender stamped itself with its bare @handle; a relayed `@hermes` is another machine's default, so the stamp
    # names it as THIS gateway can reply to it (#103731).
    text = relay.qualify_stamp(envelope.message, envelope.from_handle, envelope.from_connection, rows,
                               Roster.of(home).taken())
    request = DeliveryId(RELAYED + envelope.id)
    db = target.services.state
    chat = bot_chat.find(db)
    fresh = chat is None or where(target, chat, request) is None
    record = author(envelope) if fresh else None
    if record is not None:   # before the admission: the turn reads it when it starts
        db.write(lambda conn: conn.execute(
            "INSERT INTO state_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (AUTHOR + request, record)))
    try:
        session = admit(target, request, text, cwd).session
    except BaseException as error:
        if record is not None:
            db.write(lambda conn: conn.execute("DELETE FROM state_meta WHERE key = ?", (AUTHOR + request,)))
        if isinstance(error, Reused):
            # The id came before with other words: that first message is the delivery; this one is refused for good.
            return Receipt("failed", envelope.id, refused=True, reason="invalid_params",
                           error="a different message was already delivered under this id")
        raise
    found = where(target, session, request)
    if found is None:   # admitted and gone again: the conversation was removed meanwhile
        return Receipt("failed", envelope.id, reason="unknown",
                       error="the message was admitted but its Bot Chat is gone")
    status = _STATUS.get(str(found["status"]))
    if status is None:   # cancelled
        return Receipt("failed", envelope.id, reason="cancelled",
                       error=f"@{name}'s turn was stopped before it answered")
    if status in ("settled", "failed"):
        db.write(lambda conn: conn.execute("DELETE FROM state_meta WHERE key = ?", (AUTHOR + request,)))
    return Receipt(status, envelope.id, reply=_text(found.get("reply")), error=_text(found.get("error")),
                   reason=_text(found.get("reason")))


_STATUS: dict[str, RelayStatus] = {s: s for s in ("queued", "claimed", "settled", "failed", "ambiguous")}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None
