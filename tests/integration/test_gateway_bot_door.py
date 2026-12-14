"""`message_agent`'s door in the gateway: a message to a teammate is admitted into its Bot Chat once, and the
teammate's answer wakes the sender's Bot Chat once, with main's outcome sentence first, even across a restart.

main: bots/dm_delivery.py (`_start_delivery`: ack `queued` + delivery id, notify-only ack; `_wait_live_dm`: the
runner's output `{"outcome", status, reply, delivery_id}` is the sender's wake), bots/dm_outcome.py
(`outcome_line`, `combined_summary`), bots/dm_coordination.py (a fan-out wakes once, when all are done).
"""

import json
import threading
import time
from contextlib import ExitStack, closing
from pathlib import Path

from tests.integration.test_gateway_reactions import Agent

from hermes.core.config.views import GatewayBotLoopGuardSection
from hermes.core.home import Home, ProfileId
from hermes.core.units import Seconds
from hermes.gateway.bots import botchat
from hermes.gateway.bots.chain import Chains
from hermes.gateway.bots.door import GatewayDoor, settle
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.host import App, Ended, Host, Job, start
from hermes.rpc.types import Message, MessageId, TextPart
from hermes.store import bot_deliveries
from hermes.store.admissions import Status
from hermes.store.bot_deliveries import Delivery
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore
from hermes.tools.bots.message import Gate, Route


class Recording(Agent):
    def __init__(self, home: Path) -> None:
        super().__init__(home)
        self.texts: list[str] = []
        self.started = threading.Event()

    def run(self, job: Job, host: Host) -> Ended:
        self.texts.append(job.text)
        if "take your time" not in job.text:
            return super().run(job, host)
        # A long turn: it runs until it is stopped, as an engine returns soon after `job.cancel` is set.
        store, now = SessionStore(self.db), time.time()
        user = MessageRecord(role="user", content=job.text, timestamp=now, uid=job.request)
        created = store.row(job.session) is None
        if created:
            store.create(SessionRecord(id=job.session, source="loopback", model="m", started_at=now, cwd="/",
                                       profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                                       billing_provider="custom", billing_base_url="http://x"), user)
        else:
            store.append(job.session, user)
        host.begin(Message(id=MessageId(job.request), role="user", parts=(TextPart(text=job.text),),
                           created_at=now), created)
        self.started.set()
        return Ended("interrupted") if job.cancel.wait(Seconds(10)) else Ended("answered")


def _served(stack: ExitStack, root: Path, *names: str) -> tuple[dict[str, App], dict[str, Recording]]:
    apps, engines = {}, {}
    for name in names:
        home = Home.at(root) if name == "default" else Home.of(root, ProfileId.parse(name))
        home.path.mkdir(parents=True, exist_ok=True)
        engine = Recording(home.path)
        stack.enter_context(closing(engine.db))
        apps[name] = stack.enter_context(closing(start(home, engine=engine)))
        engines[name] = engine
    return apps, engines


def _door(apps: dict[str, App], root: Path) -> GatewayDoor:
    sender = apps["default"]
    chains = Chains(lambda: GatewayBotLoopGuardSection.parse({}))
    return GatewayDoor(sender, session_ref(botchat.ensure(sender.services.state)), apps.get, root, lambda: None, chains)


def _settled(apps: dict[str, App], root: Path, now: float = 0.0) -> int:
    for app in apps.values():
        app.services.live.join(5)
    return settle(apps["default"], apps.get, root, now)


def _wake(engine: Recording) -> dict[str, object]:
    (text,) = [t for t in engine.texts if t.startswith("[IMPORTANT: Your message to")]
    return json.loads(text.split("Output:\n", 1)[1].removesuffix("]"))


def test_a_message_reaches_the_teammate_once_and_its_answer_wakes_the_sender_once(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        door = _door(apps, tmp_path)
        eve = Route("local", "eve", "@eve")
        ack = door.deliver(eve, "Message from 🤖 Dawn (@default): check the beds", True)
        assert (ack["status"], ack["to"], ack["detail"]) == (
            "queued", "@eve", "Durably queued for the live Bot Chat owner. Do NOT wait or resend; finish your turn.")
        assert door.deliver(eve, "Message from 🤖 Dawn (@default): check the beds", True) == ack   # a repeated call
        assert _settled(apps, tmp_path) == 1
        assert engines["eve"].texts == ["Message from 🤖 Dawn (@default): check the beds"]
        assert _wake(engines["default"]) == {"outcome": "@eve answered.", "to": "@eve", "status": "settled",
                                             "delivery_id": ack["delivery_id"], "reply": "ok"}
        assert not bot_deliveries.pending(apps["default"].services.state)
        assert _settled(apps, tmp_path) == 0    # woken once


def test_a_fan_out_wakes_the_sender_once_with_every_answer(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve", "sam")
        door = _door(apps, tmp_path)
        acks = [door.deliver(Route("local", name, f"@{name}"), "Message from 🤖 Dawn (@default): status?", True)
                for name in ("eve", "sam")]
        assert len({ack["delivery_id"] for ack in acks}) == 2
        assert _settled(apps, tmp_path) == 1
        wake = _wake(engines["default"])
        assert wake["outcome"] == "@eve answered. @sam answered."
        assert [(e["to"], e["status"], e["reply"]) for e in wake["fan_out"]] == [  # type: ignore[union-attr]
            ("@eve", "settled", "ok"), ("@sam", "settled", "ok")]


def test_notify_only_waits_for_nothing_and_an_unserved_teammate_gets_nothing(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        door = _door(apps, tmp_path)
        ack = door.deliver(Route("local", "eve", "@eve"), "[no reply needed] thanks", False)
        assert (ack["status"], ack["expects_reply"]) == ("queued", False)
        # Its receipt stays while eve works on it (the strip lists it, as main's owner receipt), then goes
        # without waking anyone.
        assert [r.id for r in bot_deliveries.pending(apps["default"].services.state)] == [ack["delivery_id"]]
        assert _settled(apps, tmp_path) == 0
        assert not bot_deliveries.pending(apps["default"].services.state)
        assert engines["eve"].texts == ["[no reply needed] thanks"]
        missing = door.deliver(Route("local", "zed", "@zed"), "hello", True)
        assert missing["reason"] == "runtime_unavailable" and "NOT sent" in str(missing["error"])
        peer = door.deliver(Route("peer", "spark", "@scribe on peer 'spark'"), "hello", True)
        assert peer["status"] == "failed" and "NOT sent" in str(peer["error"])
        assert not any(t.startswith("[IMPORTANT") for t in engines["default"].texts)


def test_a_wait_cut_by_a_restart_still_wakes_the_sender(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, _ = _served(stack, tmp_path, "default", "eve")
        ack = _door(apps, tmp_path).deliver(Route("local", "eve", "@eve"), "Message from 🤖 Dawn: plan?", True)
        apps["eve"].services.live.join(5)
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        (receipt,) = bot_deliveries.pending(apps["default"].services.state)
        assert receipt.id == ack["delivery_id"]
        assert _settled(apps, tmp_path) == 1
        assert _wake(engines["default"])["outcome"] == "@eve answered."
        assert engines["eve"].texts == []   # nothing ran twice


def test_a_teammate_whose_gateway_stopped_mid_turn_is_reported_unknown(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        ack = _door(apps, tmp_path).deliver(Route("local", "eve", "@eve"), "Message from 🤖 Dawn: plan?", True)
        apps["eve"].services.live.join(5)
        target = apps["eve"].services
        (receipt,) = bot_deliveries.pending(apps["default"].services.state)
        admission = target.live.ledger.find(receipt.target_session, receipt.id)
        assert admission is not None and admission.status is Status.TERMINAL
        target.state.write(lambda conn: conn.execute(
            "UPDATE session_admissions SET status='unknown', outcome=NULL WHERE admission_id=?", (admission.id,)))
        assert _settled(apps, tmp_path) == 1
        wake = _wake(engines["default"])
        assert (wake["status"], wake["delivery_id"]) == ("ambiguous", ack["delivery_id"])
        assert str(wake["outcome"]).startswith("@eve never answered: whether it received the request is unknown")


def test_a_request_still_being_admitted_is_not_judged_and_one_cut_off_mid_admission_is_reported(
        tmp_path: Path) -> None:
    """Found on the real gateway: the wait read a receipt between its writing and the teammate's admission, called
    it "never reached its Bot Chat" and woke the sender while the teammate had the message."""
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        sender = apps["default"].services
        chat = session_ref(botchat.ensure(sender.state))
        admitting = Delivery("bot:" + "a" * 64, "eve", "@eve", chat, True, 0.0, call="c1", epoch=sender.epoch)
        bot_deliveries.record(sender.state, admitting)
        assert _settled(apps, tmp_path) == 0
        assert bot_deliveries.pending(sender.state) == (admitting,)
        bot_deliveries.done(sender.state, admitting.id)
        cut = Delivery("bot:" + "b" * 64, "eve", "@eve", chat, True, 0.0, call="c2", epoch="an earlier run")
        bot_deliveries.record(sender.state, cut)
        assert _settled(apps, tmp_path) == 1
        wake = _wake(engines["default"])
        assert wake["status"] == "failed" and "Nothing reached them; you may resend." in str(wake["outcome"])


def test_a_fast_first_answer_waits_for_the_teammates_named_with_it(tmp_path: Path) -> None:
    """Every teammate of a call has its receipt before the first is admitted: @eve answering before @sam is even
    asked must not wake the sender with @eve alone (a second wake of the call could never be admitted)."""
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve", "sam")
        door = _door(apps, tmp_path)
        eve, sam = Route("local", "eve", "@eve"), Route("local", "sam", "@sam")
        assert door.gate([eve, sam], "status?") == Gate()
        door.deliver(eve, "Message from 🤖 Dawn (@default): status?", True)
        assert _settled(apps, tmp_path) == 0
        door.deliver(sam, "Message from 🤖 Dawn (@default): status?", True)
        assert _settled(apps, tmp_path) == 1
        assert _wake(engines["default"])["outcome"] == "@eve answered. @sam answered."


def test_the_sender_withdraws_a_queued_request_and_stops_a_running_one(tmp_path: Path) -> None:
    """main's `message_agent(cancel=<delivery_id>)` (bots/dm_coordination.cancel_own_delivery, gateway/
    session_bot_cancel.py): a queued request never runs; a running one is told to stop; either way the sender is
    woken with `cancelled`, and a stopped turn is not reported as a failure."""
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        door = _door(apps, tmp_path)
        eve = Route("local", "eve", "@eve")
        running = str(door.deliver(eve, "Message from 🤖 Dawn (@default): take your time", True)["delivery_id"])
        assert engines["eve"].started.wait(10)
        queued = str(door.deliver(eve, "Message from 🤖 Dawn (@default): then this", True)["delivery_id"])
        assert door.cancel(queued, "@eve") == {"status": "cancelled", "delivery_id": queued,
                                               "detail": "Withdrawn before it ran; it will not run."}
        assert door.cancel(running, "")["status"] == "stopping"
        assert _settled(apps, tmp_path, time.time()) == 2
        apps["default"].services.live.join(5)
        wakes = [json.loads(t.split("Output:\n", 1)[1].removesuffix("]")) for t in engines["default"].texts
                 if t.startswith("[IMPORTANT: Your message to")]
        assert sorted((w["delivery_id"], w["status"], w["outcome"]) for w in wakes) == sorted([
            (running, "cancelled", "@eve never answered: the request was cancelled."),
            (queued, "cancelled", "@eve never answered: the request was cancelled.")])
        assert engines["eve"].texts == ["Message from 🤖 Dawn (@default): take your time"]   # the queued one never ran
        assert door.cancel(queued, "")["detail"] == "That request already finished; nothing to cancel."


def test_a_cancel_names_only_this_agents_own_requests(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, _ = _served(stack, tmp_path, "default", "eve", "sam")
        door = _door(apps, tmp_path)
        ack = door.deliver(Route("local", "eve", "@eve"), "Message from 🤖 Dawn (@default): hi", True)
        assert door.cancel("123", "")["error"] == (
            "cancel takes the delivery_id from your own message_agent ack. Do not retry.")
        assert str(door.cancel(str(ack["delivery_id"]), "@sam")["error"]).startswith("No request with that delivery_id")
        assert str(door.cancel("bot:" + "0" * 64, "")["error"]).startswith("No request with that delivery_id")


def test_a_teammate_turn_its_gateway_stopped_is_not_reported_cancelled(tmp_path: Path) -> None:
    """main `_admission_outcome`: an interrupted turn reads `cancelled` only when someone stopped it; one its own
    gateway stopped (owner_stopped) is `failed`, since nobody cancelled it."""
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        ack = _door(apps, tmp_path).deliver(Route("local", "eve", "@eve"), "Message from 🤖 Dawn: take your time", True)
        assert engines["eve"].started.wait(10)
        apps["eve"].services.live.close()
        apps["eve"].services.live.join(5)
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        assert _settled(apps, tmp_path, time.time()) == 1
        apps["default"].services.live.join(5)
        wake = _wake(engines["default"])
        assert (wake["delivery_id"], wake["status"], wake["outcome"]) == (
            ack["delivery_id"], "failed",
            "@eve never answered: its gateway stopped during the turn. Do not resend blindly.")


def test_a_teammate_no_gateway_serves_leaves_nothing_to_wait_on(tmp_path: Path) -> None:
    """A gated call to @eve and @zed, where no gateway here serves zed: zed is told NOT sent, the sender is woken by
    eve's answer alone (not after a 30 minute wait), and the resend the answer allows is not a repeated ask."""
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "eve")
        door = _door(apps, tmp_path)
        eve, zed = Route("local", "eve", "@eve"), Route("local", "zed", "@zed")
        assert door.gate([eve, zed], "status?") == Gate()
        door.deliver(eve, "Message from 🤖 Dawn (@default): status?", True)
        missing = door.deliver(zed, "Message from 🤖 Dawn (@default): status?", True)
        assert missing["reason"] == "runtime_unavailable" and "NOT sent" in str(missing["error"])
        assert [r.target for r in bot_deliveries.pending(apps["default"].services.state)] == ["eve"]
        assert _settled(apps, tmp_path) == 1
        assert _wake(engines["default"]) | {"delivery_id": ""} == {
            "outcome": "@eve answered.", "to": "@eve", "status": "settled", "delivery_id": "", "reply": "ok"}
        assert door.gate([zed], "status?") == Gate()
