"""Bot Mode's door into the Bot Chats this gateway serves (`message_agent`'s `BotDoor`), and the wait that
carries each teammate's answer back to the sender.

main (bots/dm_delivery.py `_start_delivery`, `_wait_live_dm`; bots/dm_outcome.py; bots/dm_coordination.py
`fan_out`): a message to a local teammate is admitted into that teammate's Bot Chat by its live owner and
acknowledged `queued`; a background runner waits for the teammate's turn and its output, one plain outcome
sentence plus the record, wakes the sender's Bot Chat. A call to several teammates wakes the sender once, when
every one of them is done, the answered ones first.

Here the gateway is the live owner of every profile it serves: the door admits the message through the
teammate's rpc registry (`botchat.admit`, once per delivery id), a receipt in the sender's `state.db` names it, and
`watch` settles receipts from the teammate's registry and admits the wake into the sender's Bot Chat as a notice
turn, under an id derived from the call, before it drops the receipts. A gateway that stops in between finishes the
wait at its next start.
"""

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.json import JsonObject
from hermes.gateway.bots.botchat import DeliveryId, admit
from hermes.gateway.bots.chain import Author, Chains
from hermes.rpc import events as ev
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.host import Busy, BusyElsewhere
from hermes.rpc.types import RequestId
from hermes.store import bot_chat, bot_deliveries
from hermes.store.admissions import Reused, Status
from hermes.store.bot_deliveries import Delivery, Failure
from hermes.store.db import StoreError
from hermes.tools.bots import relay
from hermes.tools.bots.message import Gate, Route, no_owner, reason
from hermes.tools.bots.roster import Roster

if TYPE_CHECKING:
    from hermes.gateway.bots.lanes import Peers
    from hermes.rpc.host import App
    from hermes.rpc.types import SessionId

log = logging.getLogger("hermes.gateway.bots")

QUEUED_DETAIL = "Durably queued for the live Bot Chat owner. Do NOT wait or resend; finish your turn."
NOTIFY_ONLY_DETAIL = "Sent as notify-only: no reply comes back and nothing will wake you. Do not resend."
WAIT_LIMIT = 30 * 60
"""main's `_LIVE_WAIT_MAX_SECONDS`: past it the sender is told the request is still pending, not to resend."""
NOT_YET = ("queued", "claimed", "pending")
REFUSALS = (Busy, BusyElsewhere, Reused, KeyError, RuntimeError, StoreError, sqlite3.Error, OSError)
"""What a profile's registry or store answers when it cannot take a message now (busy elsewhere, shutting down, the
id reused for other text, the disk)."""
AUTHOR = "hermes.bots.author.v1:"
"""state_meta key in the TEAMMATE's store: who sent the message a delivery admitted, at which hop (main's author
envelope; only the runtime writes it, so a model cannot reset its chain)."""
PREVIEW_CHARS = 140
ONE_REPLY_PATH = ("{label} messaged you this turn and your final response already goes back to them: put your reply in "
                  "it instead of messaging them. Do not retry.")


def preview(text: str) -> str:
    """The message as the strip shows it: without the `Message from 🤖 … (@x): ` signature, on one line, at most 140
    characters (main's `delivery_status._preview`)."""
    head, sep, body = text.partition("): ")
    if sep and head.startswith("Message from "):
        text = body
    text = " ".join(text.split())
    return text if len(text) <= PREVIEW_CHARS else text[: PREVIEW_CHARS - 1] + "…"


def outcome_line(to: str, entry: JsonObject) -> str:
    """One plain sentence for a request's final record (main's `dm_outcome.outcome_line`)."""
    status = entry.get("status")
    if status == "settled":
        return f"{to} answered." if entry.get("reply") else f"{to} finished its turn without replying."
    why = str(entry.get("error") or entry.get("detail") or "").strip().rstrip(".")
    if status == "cancelled":
        return f"{to} never answered: the request was cancelled."
    if status in NOT_YET:
        where = {"unreachable": "its gateway is not reachable",
                 "waiting_approval": "it is waiting for its own user to approve a command",
                 "waiting_clarify": "it is waiting for its own user to answer a question",
                 "paused": "it is not starting new turns (restarting or updating)",
                 "working": "its turn is still running"}.get(str(entry.get("target_state") or ""),
                                                             "it has not finished")
        return (f"{to} never answered within the wait: {where}. The request is still on their side and its "
                "answer will NOT wake you; tell your user, do not resend.")
    if status == "ambiguous":
        return (f"{to} never answered: whether it received the request is unknown ({why}). It may still run "
                "once their gateway is back; do not resend.")
    safe = "NOT sent" in why or "safe to resend" in why
    return (f"{to} never answered: {why or 'the delivery failed'}. "
            + ("Nothing reached them; you may resend." if safe else "Do not resend blindly."))


def combined_summary(entries: list[JsonObject]) -> str:
    """A fan-out's lead line: every teammate's sentence, answered ones first (main's `combined_summary`)."""
    lines = [outcome_line(str(e.get("to") or "a teammate"), e) for e in entries]
    return " ".join(sorted(lines, key=lambda line: " never answered" in line))


@dataclass(slots=True)
class GatewayDoor:
    """The door of one Bot Chat (*session* of *app*'s profile)."""

    app: App
    session: SessionId
    peers: Peers
    cwd: Path
    notify: Callable[[], None]
    chains: Chains
    _hop: int = 1
    _body: str = ""
    _gated: tuple[str, str] = ("", "")
    """(request, call) of the last gated call: its deliveries share the call and wake the sender together."""

    def _turn(self) -> tuple[str, Author | None]:
        """This conversation's running request and, when a teammate's message started it, that teammate."""
        running = self.app.services.live.running_request(self.session)
        request = running[1] if running else ""
        if not request.startswith(("bot:", RELAYED)):   # a person's message, or the machinery's
            return request, None
        row = self.app.services.state.read(lambda conn: conn.execute(
            "SELECT value FROM state_meta WHERE key = ?", (AUTHOR + request,)).fetchone())
        try:
            raw = json.loads(row[0]) if row else None
            return request, Author(str(raw["id"]), int(raw["hops"]), bool(raw["reply"])) if raw else None
        except (KeyError, TypeError, ValueError):
            return request, None

    def gate(self, routes: list[Route], body: str) -> Gate:
        request, author = self._turn()
        # The id a turn the message starts would carry as its author (main's recipient_key): `bot:<profile>` here,
        # `bot:<connection>/<profile>` across the relay, so the reply rules see a relayed teammate as the same bot.
        keys = {r.recipient: ("peer:" if r.kind == "peer" else "bot:") + r.recipient for r in routes}
        # One reply path (#95074): the answer to a teammate's message goes back in this turn's final response. Never
        # sent, so it takes no hop and no ask.
        refused = {r.recipient: ONE_REPLY_PATH.format(label=r.label) for r in routes
                   if r.kind == "local" and author is not None and keys[r.recipient] == author.id}
        asked = {name: key for name, key in keys.items() if name not in refused}
        if not asked:
            return Gate(None, refused)
        verdict = self.chains.admit(self.session, request, author, request.startswith("wake:"),
                                    list(asked.values()), body)
        self._hop, self._body = verdict.hop, body
        refused |= {name: verdict.refused[key] for name, key in asked.items() if key in verdict.refused}
        notify = frozenset(name for name, key in asked.items() if key in verdict.notify_only)
        if verdict.refusal is None:
            # Every teammate of the call has its receipt before the first is admitted: a fast answer never wakes
            # the sender before the others are even asked.
            call = _digest([self.app.services.home.profile.name, self.session, request, body])
            self._gated = (request, call)
            sending = [r for r in routes if r.kind in ("local", "relay") and r.recipient not in refused]
            for index, found in enumerate(sending):
                bot_deliveries.record(self.app.services.state, self._receipt(found, call, index, True, body))
        return Gate(verdict.refusal, refused, notify)

    def _receipt(self, route: Route, call: str, index: int, reply: bool, text: str) -> Delivery:
        # A relayed message's id is also its envelope's: 32 hex characters, as main's relay ids.
        delivery = (RELAYED + _digest([call, route.recipient])[:32] if route.kind == "relay"
                    else "bot:" + _digest([call, route.recipient]))
        return Delivery(delivery, route.recipient, route.label, self.session, reply, time.time(), call=call,
                        index=index, epoch=self.app.services.epoch, preview=preview(text))

    def deliver(self, route: Route, text: str, reply: bool) -> JsonObject:
        if route.kind == "peer":
            return {"status": "failed", "to": route.label, "reason": "runtime_unavailable",
                    "error": "Messaging an agent on another gateway is not available in this version — the message "
                             "was NOT sent."}
        running = self.app.services.live.running_request(self.session)
        request = running[1] if running else ""
        db = self.app.services.state
        gated_request, call = self._gated
        if gated_request != request or not call:   # delivered without a gate (no chain rules here)
            call = _digest([self.app.services.home.profile.name, self.session, request, text])
        named = [r for r in bot_deliveries.pending(db) if r.call == call]
        receipt = self._receipt(route, call, len(named), reply, text)
        receipt = next((replace(r, reply=reply, preview=receipt.preview) for r in named if r.id == receipt.id), receipt)
        delivery = DeliveryId(receipt.id)
        if route.kind == "relay":
            return self._relay(route, receipt, text, reply)
        target = self.peers(route.recipient)
        if target is None:
            # Nothing is sent: the gate's receipt and ask go too, so the call's wake does not wait on it and the
            # resend the answer allows is not refused as a repeat.
            bot_deliveries.done(db, delivery)
            self.chains.release(self.session, "bot:" + route.recipient, self._body)
            return no_owner(route, text, reply) | {"to": route.label}
        # The receipt first: a stop right after the admission still finds what it has to wait for.
        bot_deliveries.record(db, receipt)
        author = json.dumps({"id": f"bot:{self.app.services.home.profile.name}", "hops": self._hop, "reply": reply})
        try:
            target.services.state.write(lambda conn: conn.execute(
                "INSERT INTO state_meta(key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value", (AUTHOR + delivery, author)))
            admitted = admit(target, delivery, text, self.cwd)
        except BaseException as error:
            # Nothing was admitted: no receipt, no author record, and the ask is the sender's to make again.
            bot_deliveries.done(db, delivery)
            target.services.state.write(lambda conn: conn.execute(
                "DELETE FROM state_meta WHERE key = ?", (AUTHOR + delivery,)))
            self.chains.release(self.session, "bot:" + route.recipient, self._body)
            if not isinstance(error, REFUSALS):
                raise
            message = f"{route.label} could not take the message ({error}) — the message was NOT sent; it is safe " \
                      "to resend once it is up."
            return {"status": "failed", "delivery_id": delivery, "to": route.label, "error": message,
                    "reason": reason(str(error))}
        # A notify-only message keeps its receipt too, so the strip shows it until the teammate is done; it never
        # wakes the sender (main: the owner's receipt of any delivery, the waiting runner only for a reply).
        bot_deliveries.record(db, replace(receipt, target_session=admitted.session))
        self.notify()
        if not reply:
            return {"status": "queued", "delivery_id": delivery, "to": route.label, "expects_reply": False,
                    "detail": NOTIFY_ONLY_DETAIL}
        return {"status": "queued", "delivery_id": delivery, "to": route.label, "detail": QUEUED_DETAIL}

    def _relay(self, route: Route, receipt: Delivery, text: str, reply: bool) -> JsonObject:
        """Queue the message for the desktop to carry to the agent on another connection (main's
        `_try_relay_delivery`); the reply it writes back settles the receipt like a teammate's answer."""
        home, db = self.app.services.home, self.app.services.state

        def unsent(answer: JsonObject) -> JsonObject:
            bot_deliveries.done(db, receipt.id)
            self.chains.release(self.session, "bot:" + route.recipient, self._body)
            return answer

        row = next((a for a in relay.live_roster(home.path, time.time())
                    if f"{a.connection_id}/{a.profile}" == route.recipient), None)
        if row is None:   # the desktop's roster changed since the route was resolved
            return unsent({"error": f"{route.label} is not on a connected machine any more — the message was NOT "
                                    "sent.", "reason": "runtime_offline"})
        bot_deliveries.record(db, receipt)
        me = home.profile.name
        try:
            envelope = relay.enqueue(home.path, row, text, me, Roster.of(home).handle(me), time.time(),
                                     receipt.id.removeprefix(RELAYED))
        except relay.Offline as offline:
            return unsent({"error": str(offline), "reason": offline.reason})
        except OSError as error:
            return unsent({"error": f"The message to {route.label} could not be queued ({error}) — it was NOT sent; "
                                    "it is safe to resend.", "reason": "runtime_unavailable"})
        self.app.services.streams.emit(None, ev.RelayPending())   # the desktop drains now (main #93091)
        self.notify()
        if not reply:
            return {"status": "queued", "delivery_id": envelope.id, "to": route.label, "expects_reply": False,
                    "detail": NOTIFY_ONLY_DETAIL}
        return {"status": "queued", "delivery_id": envelope.id, "to": route.label, "detail": QUEUED_DETAIL}

    def cancel(self, delivery: str, target: str) -> JsonObject:
        """Withdraw this agent's own queued request, or stop the turn it started (main's
        `dm_coordination.cancel_own_delivery` + `session_bot_cancel`). The wait then wakes the sender with
        `cancelled`, as for any other ending."""
        if relay.ENVELOPE_ID.match(delivery) and any(
                r.id == RELAYED + delivery for r in bot_deliveries.pending(self.app.services.state)):
            return _cancel_refused("No request with that delivery_id to a teammate on this install (requests to "
                                   "another machine cannot be cancelled). Do not retry.")
        if not _DELIVERY.fullmatch(delivery):
            return _cancel_refused("cancel takes the delivery_id from your own message_agent ack. Do not retry.")
        named = target.strip().lstrip("@")
        receipt = next((r for r in bot_deliveries.pending(self.app.services.state) if r.id == delivery
                        and (not named or named in (r.target, r.label.lstrip("@")))), None)
        if receipt is None:
            failed = next((f for f in bot_deliveries.failures(self.app.services.state, time.time())
                           if f.delivery.id == delivery), None)
            if failed is not None:
                return {"status": failed.status, "delivery_id": delivery, "detail": ALREADY_FINISHED}
            return _cancel_refused("No request with that delivery_id to a teammate on this install (requests to "
                                   "another machine cannot be cancelled). Do not retry.")
        teammate = self.peers(receipt.target)
        if teammate is None:
            return _cancel_refused(f"Cancel failed: {receipt.label} is not served by this gateway.")
        session = receipt.target_session
        admission = teammate.services.live.ledger.find(session, delivery) if session else None
        if session is None or admission is None:
            return _cancel_refused("That request has no admission to cancel (its outcome is unknown). Do not retry.")
        if admission.status in (Status.TERMINAL, Status.UNKNOWN):
            return {"status": "terminal", "delivery_id": delivery, "detail": ALREADY_FINISHED}
        queued = admission.status is Status.QUEUED
        if not teammate.services.live.cancel_request(session, RequestId(delivery)):
            return {"status": "terminal", "delivery_id": delivery, "detail": ALREADY_FINISHED}
        self.notify()
        if queued:
            return {"status": "cancelled", "delivery_id": delivery,
                    "detail": "Withdrawn before it ran; it will not run."}
        return {"status": "stopping", "delivery_id": delivery,
                "detail": "Its turn was running and was told to stop; you will be woken with how it ended."}


_DELIVERY = re.compile(r"bot:[0-9a-f]{64}")
RELAYED = "relay:"
"""The receipt id prefix of a message the desktop relays to another connection."""
ALREADY_FINISHED = "That request already finished; nothing to cancel."


def _cancel_refused(message: str) -> JsonObject:
    return {"error": message, "reason": reason(message)}


def _digest(parts: list[str]) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def outcome(receipt: Delivery, peers: Peers, now: float, epoch: str, home: Path | None = None) -> JsonObject | None:
    """The final record of *receipt*, or None while its teammate still works on it (or this run still admits it).
    *home*: the sender's profile folder, where a relayed message's reply lands."""
    if receipt.id.startswith(RELAYED):
        entry: JsonObject = {"to": receipt.label, "delivery_id": receipt.id.removeprefix(RELAYED)}
        answer = relay.read_reply(home, receipt.id.removeprefix(RELAYED)) if home is not None else None
        if answer is None:
            if now - receipt.created_at < relay.REPLY_WAIT:
                return None
            return entry | {"status": "queued", "target_state": "unreachable"}
        if answer.error:
            return entry | {"status": "failed", "error": answer.error, "reason": answer.reason or "unknown"}
        return entry | {"status": "settled", **({"reply": answer.reply} if answer.reply else {})}
    if receipt.target_session is None and receipt.epoch == epoch:
        # Still being admitted in this run (or named at the gate and never sent): judged once the wait is over.
        if now - receipt.created_at < WAIT_LIMIT:
            return None
        return {"to": receipt.label, "delivery_id": receipt.id, "status": "ambiguous",
                "error": "its admission never finished"}
    target = peers(receipt.target)
    entry = {"to": receipt.label, "delivery_id": receipt.id}
    if target is None:
        if now - receipt.created_at < WAIT_LIMIT:
            return None
        return entry | {"status": "queued", "target_state": "unreachable"}
    session = receipt.target_session or bot_chat.find(target.services.state)
    found = where(target, session, receipt.id) if session else None
    if found is None:
        return entry | {"status": "failed", "error": "the message never reached its Bot Chat — it was NOT sent; it "
                                                     "is safe to resend"}
    if found["status"] in ("queued", "claimed"):
        if now - receipt.created_at < WAIT_LIMIT:
            return None
        return entry | {"status": "queued", "target_state": "working"}
    return entry | found


def where(target: App, session: SessionId, request: str) -> JsonObject | None:
    """Where the message admitted under *request* into *session* of *target* stands: `queued` (not started),
    `claimed` (its turn runs), or how its turn ended; None when it was never admitted there."""
    admission = target.services.live.ledger.find(session, request)
    if admission is None:
        return None
    if admission.status is Status.UNKNOWN:
        return {"status": "ambiguous", "error": "its gateway stopped during the turn"}
    if admission.status is not Status.TERMINAL:
        return {"status": "queued" if admission.status is Status.QUEUED else "claimed"}
    if admission.outcome == "answered":
        try:
            text = target.services.catalog.reply_to(session_ref(session), request)
        except KeyError:
            text = ""
        return {"status": "settled", **({"reply": text} if text else {})}
    if admission.outcome in ("cancelled", "interrupted"):
        # A turn stopped mid-run (the sender's cancel, or a Stop on the teammate) did not fail (main
        # `_admission_outcome`): the sender hears `cancelled`, never a failure to retry.
        return {"status": "cancelled"}
    if admission.outcome == "shutdown":
        return {"status": "failed", "error": "its gateway stopped during the turn", "reason": "unknown"}
    return {"status": "failed", "error": f"its turn ended without an answer ({admission.outcome})", "reason": "unknown"}


def wake_text(entries: list[JsonObject], relayed: Delivery | None = None) -> str:
    """What wakes the sender: main's completion notice of its delivery runner, the outcome first; for a lone message
    the desktop relayed, of main's reply waiter (`dm_delivery._wait_reply_main`), which prints the reply as text."""
    names = ", ".join(str(e["to"]) for e in entries)
    if relayed is not None and len(entries) == 1:
        output = relay_output(relayed, entries[0])
    elif len(entries) == 1:
        output = json.dumps({"outcome": outcome_line(str(entries[0]["to"]), entries[0]), **entries[0]},
                            ensure_ascii=False)
    else:
        output = json.dumps({"outcome": combined_summary(entries), "fan_out": list(entries)}, ensure_ascii=False)
    return f"[IMPORTANT: Your message to {names} is done.\nOutput:\n{output}]"


def relay_output(receipt: Delivery, entry: JsonObject) -> str:
    """main's reply waiter output; it names the agent by its connection's id, as the envelope does."""
    label = f"{receipt.label.partition(' on ')[0]} on {receipt.target.partition('/')[0]}"
    if entry.get("status") == "settled":
        return f"Reply from {label}:\n{entry.get('reply') or '(empty reply)'}"
    if entry.get("status") == "queued":   # the reply wait ran out
        return (f"No reply from {label} within {relay.REPLY_WAIT}s. The message may still be delivered when the "
                "Desktop reconnects; do not resend blindly.")
    code = str(entry.get("reason") or "").strip()
    return f"Delivery to {label} failed{f' [reason: {code}]' if code else ''}: {entry.get('error') or ''}"


FAILURES = ("failed", "cancelled", "ambiguous")


def _finish(app: App, peers: Peers, receipt: Delivery, entry: JsonObject, now: float) -> None:
    """Drop a done receipt, keeping a failure for the strip; one that never reached the teammate is not kept."""
    status, error = str(entry.get("status")), str(entry.get("error") or "")
    if status in FAILURES and "NOT sent" not in error:
        bot_deliveries.fail(app.services.state, Failure(receipt, status, now, str(entry.get("reason") or ""), error))
    bot_deliveries.done(app.services.state, receipt.id)
    if (target := peers(receipt.target)) is not None:
        target.services.state.write(lambda conn: conn.execute(
            "DELETE FROM state_meta WHERE key = ?", (AUTHOR + receipt.id,)))


def settle(app: App, peers: Peers, cwd: Path, now: float) -> int:
    """Wake the sender for every call whose teammates are all done; the number of calls settled. A notify-only
    receipt is dropped when its teammate is done and wakes nobody."""
    receipts = bot_deliveries.pending(app.services.state)
    calls: dict[str, list[Delivery]] = {}
    for receipt in sorted(receipts, key=lambda r: r.index):
        calls.setdefault(receipt.call or receipt.id, []).append(receipt)
    settled = 0
    for call, members in calls.items():
        entries = [outcome(receipt, peers, now, app.services.epoch, app.services.home.path) for receipt in members]
        for receipt, entry in zip(members, entries, strict=True):
            if not receipt.reply and entry is not None:
                _finish(app, peers, receipt, entry, now)
        waited = [(receipt, entry) for receipt, entry in zip(members, entries, strict=True) if receipt.reply]
        if not waited or any(entry is None for _, entry in waited):
            continue
        finished = [entry for _, entry in waited if entry is not None]
        session = members[0].sender_session
        try:
            lone = waited[0][0] if len(waited) == 1 and waited[0][0].id.startswith(RELAYED) else None
            admit(app, DeliveryId("wake:" + call), wake_text(finished, lone), cwd, session=session)
        except Reused:
            # This call already woke the sender with other words: a second wake can never be admitted.
            log.error("Bot Mode call %s already woke %s; its later answers are dropped", call, session)
        except REFUSALS:
            log.exception("Could not wake %s with its teammates' answers", session)
            continue
        for receipt, entry in waited:
            _finish(app, peers, receipt, entry or {}, now)
        settled += 1
    return settled


async def watch(app: App, peers: Peers, cwd: Path, wake: asyncio.Event) -> None:
    """Settle this profile's open requests as their teammates finish, for as long as the gateway runs."""
    while True:
        wake.clear()
        try:
            await asyncio.to_thread(settle, app, peers, cwd, time.time())
        except (StoreError, sqlite3.Error, OSError):
            log.exception("Bot Mode deliveries could not be settled")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(wake.wait(), timeout=1)
