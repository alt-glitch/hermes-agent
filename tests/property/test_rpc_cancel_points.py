"""An interrupt is never lost, wherever it lands in the start of a turn (`plans/deps.md` item 9: a cancel
sent within ~600 ms of a prompt was acknowledged with `turn.stopping`, then the turn started and the
answer streamed in full).

Over the real live registry (`hermes.rpc.live.sessions.Live`), the real turn engine
(`hermes.rpc.live.engine.AgentEngine`) and a real `hermes.agent.Session` (real home, `state.db`, real
HTTP to `tests/e2e/fake_provider.py`). The turn's own thread stops at a gate at one point of its start;
the test thread interrupts while it waits there, then opens the gate. No wall-clock waits: each side
waits on the event it means.

Points: before the claim (nothing to interrupt yet), after the claim before the engine runs, after the
agent session is opened, inside `Session.run_turn` before its own cancel exists, after the user row is
stored (`turn.started`), after the reply is requested (`message.started`), after the first streamed
delta, and mid-stream (after the n-th delta).

Invariants: an interrupt that was acknowledged (it named the turn, `turn.stopping` went out) ends that
turn `interrupted`; no text or reasoning delta of the turn follows its `turn.stopping` on the stream;
an interrupt acknowledged before the reply was requested asks the model nothing and stores no reply
(only the failed-turn boundary row an unanswered turn gets);
every turn ends exactly once. An interrupt with nothing running is not acknowledged and the turn
answers in full.
"""

import json
import os
import threading
import uuid
from pathlib import Path
from typing import Any, cast

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.core.home import Home
from hermes.rpc import events as ev
from hermes.rpc.live.engine import AgentEngine, _Open
from hermes.rpc.live.sessions import Ended, Host, Job, Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import Epoch, MessageId, RequestId, SessionId, TurnId
from hermes.store.admissions import Admissions
from hermes.store.catalog import Catalog
from hermes.store.sessions import open_state

ANSWER = "The whole answer, streamed in many small pieces so a stop can land between any two of them."
POINTS = ["before_claim", "claimed", "opened", "turn_entered", "user_stored", "message_started", "delta"]
BEFORE_REQUEST = {"claimed", "opened", "turn_entered", "user_stored"}
WAIT = 30.0


class Gate:
    """The turn's thread stops here once, at the chosen point, until the test has interrupted."""

    def __init__(self, point: str, nth: int) -> None:
        self.point, self.nth = point, nth
        self.reached, self.release = threading.Event(), threading.Event()
        self.deltas = 0

    def at(self, point: str) -> None:
        if point == "delta":
            self.deltas += 1
            if self.deltas != self.nth:
                return
        if point != self.point or self.reached.is_set():
            return
        self.reached.set()
        assert self.release.wait(WAIT), "the test never opened the gate"


class GatedEngine(AgentEngine):
    """The real engine, with the gate called at each point of a turn's start."""

    gate: Gate | None = None

    def run(self, job: Job, host: Host) -> Ended:
        gate = self.gate
        assert gate is not None
        gate.at("claimed")
        return super().run(job, cast(Host, _GatedHost(host, gate)))   # every other call passes through

    def _session(self, key: SessionId, create: NewSession | None, *, for_turn: bool = False) -> tuple[_Open, bool]:
        opened, created = super()._session(key, create, for_turn=for_turn)
        gate, session = self.gate, opened.session
        assert gate is not None
        lease = type(session)._lease.__get__(session)

        def entered() -> Any:   # `Session.run_turn` calls this before it makes the turn's cancel
            gate.at("turn_entered")
            return lease()

        session.__dict__["_lease"] = entered
        gate.at("opened")
        return opened, created


class _GatedHost:
    """The registry's host, with the gate called after the calls that mark a point."""

    def __init__(self, host: Host, gate: Gate) -> None:
        self._host, self._gate = host, gate

    def __getattr__(self, name: str) -> Any:
        return getattr(self._host, name)

    def begin(self, user: Any, created: bool) -> None:
        self._host.begin(user, created)
        self._gate.at("user_stored")

    def message_started(self, message: MessageId) -> None:
        self._host.message_started(message)
        self._gate.at("message_started")

    def text(self, message: MessageId, delta: str) -> None:
        self._host.text(message, delta)
        self._gate.at("delta")


def run(tmp: Path, point: str, nth: int) -> tuple[TurnId | None, TurnId | None, list[ev.Event], list[dict]]:
    """One turn with an interrupt at *point*: (what the interrupt named, the turn, its session's
    events in stream order, the provider's chat requests)."""
    home, log = tmp / "home", tmp / "requests.jsonl"
    home.mkdir(parents=True)
    server = fake_provider.serve([{"text": ANSWER}], log)
    (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                      f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
    key = SessionId(uuid.uuid4().hex)
    events: list[ev.Event] = []

    def observe(stream: SessionId | None, _seq: int, event: ev.Event) -> None:
        if stream == key:
            events.append(event)

    state = open_state(home)
    catalog = Catalog(state)
    environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home)}
    engine = GatedEngine(home=Home.at(home), catalog=catalog, environ=environ)
    gate = engine.gate = Gate(point, nth)
    live = Live(Streams(Epoch("e"), observer=observe), Admissions(state), engine, epoch=1)

    def exists(session: SessionId) -> bool:
        return catalog.get(session) is not None

    try:
        stopped = live.interrupt(key, None) if point == "before_claim" else None
        receipt = live.send(Send(session=key, request=RequestId(uuid.uuid4().hex), text="Tell me everything.",
                                 create=NewSession(source="desktop", cwd=str(tmp))), exists)
        if point != "before_claim":
            assert gate.reached.wait(WAIT), f"the turn never reached {point}"
            stopped = live.interrupt(key, receipt.turn)
            gate.release.set()
        live.join(WAIT)
        assert live.running(key) is None, "the turn did not end"
    finally:
        gate.release.set()
        live.close()
        live.join(WAIT)
        engine.close()
        state.close()
        server.shutdown()
        server.server_close()
    requests = [json.loads(line)["body"] for line in log.read_text().splitlines()] if log.exists() else []
    return stopped, receipt.turn, events, [body for body in requests if body.get("tools")]


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(point=st.sampled_from(POINTS), nth=st.integers(1, 6))
@example(point="before_claim", nth=1)
@example(point="claimed", nth=1)
@example(point="opened", nth=1)
@example(point="turn_entered", nth=1)
@example(point="user_stored", nth=1)
@example(point="message_started", nth=1)
@example(point="delta", nth=1)
@example(point="delta", nth=4)
def test_an_acknowledged_interrupt_ends_its_turn_interrupted(tmp_path_factory: Any, point: str, nth: int) -> None:
    stopped, turn, events, requests = run(tmp_path_factory.mktemp("cancel"), point, nth)
    finished = [e for e in events if isinstance(e, ev.TurnFinished) and e.turn == turn]
    assert len(finished) == 1, f"turn {turn} ended {len(finished)} times"
    stopping = [i for i, e in enumerate(events) if isinstance(e, ev.TurnStopping) and e.turn == turn]
    streamed = "".join(e.text for e in events if isinstance(e, ev.TextDelta))
    if point == "before_claim":
        assert stopped is None and not stopping
        assert finished[0].outcome == "answered" and streamed == ANSWER
        return
    assert stopped == turn, f"the interrupt at {point} was not acknowledged"
    assert len(stopping) == 1
    assert finished[0].outcome == "interrupted", f"acknowledged at {point}, the turn ended {finished[0].outcome}"
    late = [e for e in events[stopping[0]:] if isinstance(e, ev.TextDelta | ev.ReasoningDelta)]
    assert not late, f"acknowledged at {point}, {len(late)} deltas streamed after turn.stopping"
    # Replies, not the boundary row `main` stores for a turn that ended unanswered.
    replies = [e for e in events if isinstance(e, ev.MessageCommitted) and e.message.role == "assistant"
               and e.message.display_kind != "failed_turn"]
    if point in BEFORE_REQUEST:
        assert not requests, f"acknowledged at {point}, the model was still asked"
        assert not replies, f"acknowledged at {point}, a reply was still stored"
