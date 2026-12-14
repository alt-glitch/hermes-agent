"""The "Waiting on teammates" rows (`bots.deliveries`) of a sender whose teammates this gateway serves: each request
reads queued, working, waiting on the user or failed from the teammate's own state, answered ones drop off, failures
stay for a day, and nothing is written or resent by reading.

main: bots/delivery_status.py (`delivery_state`, `_preview`, FAILED_VISIBLE_SECONDS), gateway/session_teammate_waits.py
(the owner join: `waiting_on_you` only for the turn running this very delivery), tests/gateway/
test_session_teammate_waits.py.
"""

import time
from contextlib import ExitStack, closing
from pathlib import Path
from typing import Any

from tests.integration.test_gateway_approvals import Asking
from tests.integration.test_gateway_bot_door import Recording, _door, _wake
from tests.integration.test_gateway_reactions import Agent

from hermes.core.home import Home, ProfileId
from hermes.gateway.bots.waits import Waits
from hermes.rpc.bot_types import TeammateDelivery
from hermes.rpc.host import App, start
from hermes.rpc.types import ApprovalAnswer
from hermes.store import bot_deliveries
from hermes.store.bot_deliveries import FAILED_VISIBLE
from hermes.tools.bots.message import Route

SIGNED = "Message from 🤖 Dawn (@default): "


def _served(stack: ExitStack, root: Path, **engines: type[Agent | Asking]) -> tuple[dict[str, App], dict[str, Any]]:
    apps, made = {}, {}
    for name, kind in engines.items():
        home = Home.at(root) if name == "default" else Home.of(root, ProfileId.parse(name))
        home.path.mkdir(parents=True, exist_ok=True)
        engine = kind(home.path)
        stack.enter_context(closing(engine.db))
        apps[name] = stack.enter_context(closing(start(home, engine=engine)))
        made[name] = engine
    return apps, made


def _rows(apps: dict[str, App], now: float | None = None) -> list[TeammateDelivery]:
    return list(Waits(apps["default"], apps.get, Path.home()).deliveries(time.time() if now is None else now))


def _until(check: Any) -> None:
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_a_request_reads_waiting_on_you_while_its_turn_asks_and_drops_off_once_answered(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, default=Recording, eve=Asking)
        door = _door(apps, tmp_path)
        eve, live = Route("local", "eve", "@eve"), apps["eve"].services.live
        first = str(door.deliver(eve, SIGNED + "please approve   the\ncleanup", True)["delivery_id"])
        chat = bot_deliveries.pending(apps["default"].services.state)[0].target_session
        assert chat is not None
        _until(lambda: bool(live.streams.state(chat).prompts))
        second = str(door.deliver(eve, SIGNED + "and then the report", False)["delivery_id"])
        rows = {row.delivery_id: row for row in _rows(apps)}
        assert (rows[first].state, rows[first].waiting_on, rows[first].target, rows[first].target_handle,
                rows[first].preview) == ("waiting_on_you", "approval", "eve", "eve", "please approve the cleanup")
        # Queued behind the parked turn in the same chat: it waits on that turn, not on the user (main).
        assert (rows[second].state, rows[second].waiting_on, rows[second].preview) == (
            "queued", None, "and then the report")
        answered: set[str] = set()
        for _ in (first, second):
            _until(lambda: any(p.id not in answered for p in live.streams.state(chat).prompts))
            prompt = next(p.id for p in live.streams.state(chat).prompts if p.id not in answered)
            answered.add(prompt)
            assert live.respond(chat, prompt, ApprovalAnswer(decision="once"))
        assert settle_at(apps, tmp_path, time.time()) == 1
        assert _rows(apps) == []   # both answered: the notify-only one woke nobody, the other woke the sender once
        assert _wake(engines["default"])["outcome"] == "@eve answered."
        assert len(engines["eve"].answers) == 2


def test_a_failed_request_stays_a_day_and_one_never_sent_is_not_listed(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, engines = _served(stack, tmp_path, default=Recording, eve=Recording)
        door = _door(apps, tmp_path)
        ack = door.deliver(Route("local", "eve", "@eve"), "fail", True)
        assert settle_at(apps, tmp_path, time.time()) == 1
        assert _wake(engines["default"])["status"] == "failed"
        (row,) = _rows(apps)
        assert (row.delivery_id, row.state, row.reason, row.error) == (
            ack["delivery_id"], "failed", "unknown", "its turn ended without an answer (failed)")
        assert _rows(apps, row.since + FAILED_VISIBLE - 1) == [row]
        assert _rows(apps, row.since + FAILED_VISIBLE + 1) == []
        assert door.deliver(Route("local", "zed", "@zed"), "hello", True)["reason"] == "runtime_unavailable"
        assert len(_rows(apps)) == 1   # nothing was sent to zed: nothing to wait on, nothing failed


def test_an_unknown_outcome_reads_unknown_and_is_kept_from_a_resend(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, _ = _served(stack, tmp_path, default=Recording, eve=Recording)
        _door(apps, tmp_path).deliver(Route("local", "eve", "@eve"), SIGNED + "plan?", True)
        apps["eve"].services.live.join(5)
        (receipt,) = bot_deliveries.pending(apps["default"].services.state)
        target = apps["eve"].services
        admission = target.live.ledger.find(receipt.target_session or "", receipt.id)
        assert admission is not None
        target.state.write(lambda conn: conn.execute(
            "UPDATE session_admissions SET status='unknown', outcome=NULL WHERE admission_id=?", (admission.id,)))
        (pending,) = _rows(apps)
        assert (pending.state, pending.reason) == ("failed", "unknown_outcome")
        assert settle_at(apps, tmp_path, time.time()) == 1
        (kept,) = _rows(apps)
        assert (kept.delivery_id, kept.state, kept.reason) == (receipt.id, "failed", "unknown_outcome")


def test_reading_writes_nothing_and_old_failures_are_pruned_when_a_new_one_lands(tmp_path: Path) -> None:
    with ExitStack() as stack:
        apps, _ = _served(stack, tmp_path, default=Recording, eve=Recording)
        door = _door(apps, tmp_path)
        door.deliver(Route("local", "eve", "@eve"), "fail", True)
        apps["eve"].services.live.join(5)
        state = apps["default"].services.state

        def meta() -> list[tuple[str, str]]:
            return state.read(lambda conn: conn.execute("SELECT key, value FROM state_meta ORDER BY key").fetchall())

        before = meta()
        _rows(apps)
        _rows(apps, time.time() + 2 * FAILED_VISIBLE)
        assert meta() == before
        assert settle_at(apps, tmp_path, time.time() - 2 * FAILED_VISIBLE) == 1
        door.deliver(Route("local", "eve", "@eve"), "fail", True)
        assert settle_at(apps, tmp_path, time.time()) == 1
        assert len(bot_deliveries.failures(state, 0.0)) == 1   # the two-day-old failure went when this one landed


def settle_at(apps: dict[str, App], root: Path, now: float) -> int:
    from hermes.gateway.bots.door import settle

    for app in apps.values():
        app.services.live.join(5)
    return settle(apps["default"], apps.get, root, now)
