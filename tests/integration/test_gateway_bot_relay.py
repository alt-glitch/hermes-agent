"""Bot Mode's relay at the gateway's doors, on real profile stores: where a named bot's message is queued, what an
offline target gets, which relayed answer stands and how it wakes the sender, and what the receiving gateway admits.

main: bots/dm_delivery.py `_try_relay_delivery` (35ea64a2fc: a named bot relays through its own folder; an offline
target refused `runtime_offline`, nothing queued) and `_wait_reply_main` (the wake), bots/relay.py `write_reply`
(the first answer stands), gateway/session_bot.py `_deliver` (one admission per id).
"""

import json
import os
import time
from contextlib import ExitStack
from pathlib import Path

from tests.integration.test_gateway_bot_door import Recording, _served

from hermes.core.config.views import GatewayBotLoopGuardSection
from hermes.gateway.bots import botchat, relayed
from hermes.gateway.bots.chain import Chains
from hermes.gateway.bots.door import GatewayDoor, settle
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.host import App
from hermes.rpc.types import RequestId
from hermes.store import bot_deliveries
from hermes.tools.bots import relay
from hermes.tools.bots.message import Route, Sender, route
from hermes.tools.bots.roster import Roster

SCRIBE = {"profile": "scribe", "handle": "scribe", "connection_id": "mini", "connection_label": "Mac mini"}
ROUTE = Route("relay", "mini/scribe", "@scribe on Mac mini")
TEXT = "Message from 🤖 Work (@work): a title?"


def _door(apps: dict[str, App], name: str, root: Path) -> GatewayDoor:
    sender = apps[name]
    chains = Chains(lambda: GatewayBotLoopGuardSection.parse({}))
    return GatewayDoor(sender, session_ref(botchat.ensure(sender.services.state)), apps.get, root, lambda: None, chains)


def _wake(engine: Recording) -> str:
    (text,) = [t for t in engine.texts if t.startswith("[IMPORTANT: Your message to")]
    return text


def _settle(apps: dict[str, App], name: str, root: Path) -> int:
    for app in apps.values():
        app.services.live.join(5)
    return settle(apps[name], apps.get, root, time.time())


def test_a_named_bot_queues_in_its_own_folder_and_the_first_answer_wakes_it(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "work")
        work = apps["work"].services.home.path
        relay.write_roster(work, [SCRIBE], time.time())
        door = _door(apps, "work", tmp_path)
        gate = door.gate([ROUTE], TEXT)
        assert gate.refusal is None and not gate.refused
        ack = door.deliver(ROUTE, TEXT, True)
        assert (ack["status"], ack["to"]) == ("queued", "@scribe on Mac mini")
        assert relay.drain(tmp_path, time.time()) == []   # never the default profile's folder (35ea64a2fc)
        (envelope,) = relay.drain(work, time.time())
        assert (envelope.id, envelope.from_profile, envelope.from_handle, envelope.message) == (
            ack["delivery_id"], "work", "work", TEXT)
        assert _settle(apps, "work", tmp_path) == 0          # waiting for the desktop
        relay.write_reply(work, envelope.id, reply="Green Shoots")
        relay.write_reply(work, envelope.id, error="late timeout", reason="delivery_timeout")   # never displaces it
        assert _settle(apps, "work", tmp_path) == 1
        assert _wake(engines["work"]) == ("[IMPORTANT: Your message to @scribe on Mac mini is done.\nOutput:\n"
                                          "Reply from @scribe on mini:\nGreen Shoots]")
        assert not bot_deliveries.pending(apps["work"].services.state)
        assert relay.drain(work, time.time()) == []


def test_a_failed_relay_wakes_the_sender_with_its_reason(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default")
        relay.write_roster(tmp_path, [SCRIBE], time.time())
        door = _door(apps, "default", tmp_path)
        ack = door.deliver(ROUTE, TEXT, True)
        relay.write_reply(tmp_path, str(ack["delivery_id"]), error="HTTP 429 rate limited")
        assert _settle(apps, "default", tmp_path) == 1
        assert _wake(engines["default"]).endswith(
            "Output:\nDelivery to @scribe on mini failed [reason: provider_rate_limit]: HTTP 429 rate limited]")


def test_an_offline_agent_gets_nothing_and_the_ask_may_be_made_again(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, _engines = _served(stack, tmp_path, "default")
        relay.write_roster(tmp_path, [SCRIBE | {"online": False}], time.time())
        door = _door(apps, "default", tmp_path)
        door.gate([ROUTE], TEXT)
        ack = door.deliver(ROUTE, TEXT, True)
        assert ack["reason"] == "runtime_offline" and "NOT queued" in str(ack["error"])
        assert relay.drain(tmp_path, time.time()) == []
        assert not bot_deliveries.pending(apps["default"].services.state)
        # Nothing reached it, so the same ask once it is back is not refused as a repeat.
        relay.write_roster(tmp_path, [SCRIBE | {"online": True}], time.time())
        again = door.gate([ROUTE], TEXT)
        assert again.refusal is None and not again.refused


def test_the_receiving_gateway_admits_an_envelope_once_and_refuses_its_id_for_other_words(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "scribe")
        envelope = relayed.Envelope("a" * 32, "scribe", TEXT, "work", "work", "local")
        first = relayed.deliver(apps.get, envelope, tmp_path, tmp_path)
        assert first.status in ("queued", "claimed", "settled")
        apps["scribe"].services.live.join(5)
        settled = relayed.deliver(apps.get, envelope, tmp_path, tmp_path)
        assert (settled.status, settled.reply) == ("settled", "ok")
        assert engines["scribe"].texts == ["Message from 🤖 Work (@work@local): a title?"]
        other = relayed.deliver(apps.get, relayed.Envelope("a" * 32, "scribe", "other words"), tmp_path, tmp_path)
        assert (other.status, other.refused) == ("failed", True)
        assert engines["scribe"].texts == ["Message from 🤖 Work (@work@local): a title?"]


def test_a_relayed_turn_is_a_bot_s_from_the_other_connection_and_a_stop_fails_it(tmp_path: Path) -> None:
    """main's `delivery_turn_author`: `bot:<connection>/<profile>`, so the chain rules see that agent as a bot. A turn
    stopped before it answered is `failed`/`cancelled` here (main answers `cancelled`, which its desktop never posts
    back, so the sender waited out its reply window)."""
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default", "scribe")
        scribe = apps["scribe"].services
        envelope = relayed.Envelope("b" * 32, "scribe", "[no reply needed] take your time", "work", "work", "mini")
        relayed.deliver(apps.get, envelope, tmp_path, tmp_path)
        assert engines["scribe"].started.wait(10)
        request = "relay:" + "b" * 32
        stored = scribe.state.read(lambda conn: conn.execute(
            "SELECT value FROM state_meta WHERE key = ?", ("hermes.bots.author.v1:" + request,)).fetchone())
        assert stored is not None and json.loads(stored[0]) == {"id": "bot:mini/work", "hops": 0, "reply": False}
        assert relayed.deliver(apps.get, envelope, tmp_path, tmp_path).status == "claimed"
        chat = botchat.find(scribe.state)
        assert chat is not None and scribe.live.cancel_request(session_ref(chat), RequestId(request))
        scribe.live.join(5)
        stopped = relayed.deliver(apps.get, envelope, tmp_path, tmp_path)
        assert (stopped.status, stopped.reason) == ("failed", "cancelled")
        assert engines["scribe"].texts == ["[no reply needed] take your time"]


def test_a_roster_no_desktop_keeps_current_offers_nobody(tmp_path: Path) -> None:
    """Remote agents are offered and addressed only while a desktop re-pushes the roster (main's desktop does so
    every minute): a roster.json an earlier install left, with nothing draining the outbox, queues nothing."""
    with ExitStack() as stack:
        apps, _engines = _served(stack, tmp_path, "default")
        relay.write_roster(tmp_path, [SCRIBE], time.time())
        (tmp_path / "profile.yaml").write_text("ui_meta:\n  hermes-bots:\n    title: Chief\n")
        roster = Roster.of(apps["default"].services.home)
        assert "OTHER connected machines" in roster.section()
        fresh = Sender(roster, [], relay.live_roster(tmp_path, time.time()))
        assert route(fresh, "scribe") == ROUTE
        stale = time.time() - relay.ROSTER_FRESH - 60
        os.utime(tmp_path / "bot_relay" / "roster.json", (stale, stale))
        assert "OTHER connected machines" not in roster.section()
        left = Sender(roster, [], relay.live_roster(tmp_path, time.time()))
        assert "No teammate named 'scribe'" in str(route(left, "scribe"))
        door = _door(apps, "default", tmp_path)
        gone = door.deliver(ROUTE, TEXT, True)
        assert gone["reason"] == "runtime_offline" and "NOT sent" in str(gone["error"])
        assert relay.drain(tmp_path, time.time()) == []


def test_a_relayed_message_never_answered_wakes_the_sender_when_its_wait_runs_out(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, "default")
        relay.write_roster(tmp_path, [SCRIBE], time.time())
        ack = _door(apps, "default", tmp_path).deliver(ROUTE, TEXT, True)
        sent = time.time()
        assert settle(apps["default"], apps.get, tmp_path, sent + relay.REPLY_WAIT - 5) == 0
        assert settle(apps["default"], apps.get, tmp_path, sent + relay.REPLY_WAIT + 5) == 1
        assert _wake(engines["default"]).endswith(
            f"Output:\nNo reply from @scribe on mini within {relay.REPLY_WAIT}s. The message may still be delivered "
            "when the Desktop reconnects; do not resend blindly.]")
        assert ack["status"] == "queued" and not bot_deliveries.pending(apps["default"].services.state)
