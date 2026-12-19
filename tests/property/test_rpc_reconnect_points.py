"""T3/T8 (a late joiner's snapshot disagrees with the store), at every reconnect point: a client that
joins a session's stream at any moment gets a `reset` whose `last_message` is the newest message
`sessions.messages` shows, so "every row I hold up to `last_message`" is a true statement
(`apps/desktop/src/transcript/order.ts`), and the live turn it carries starts where the stored rows end.

Over the real registry (`_live.Live`), streams with the server's seed (`_app.newest_message`) and the
real store, with a stand-in agent stepped one row at a time. Rules: send (the user row is stored and
the turn announced), a reply row, a tool row, the turn's end, a rewind through any stored user
message (the real `sessions.rewind` handler), and a restart (a new registry over the same file).
After every rule a fresh follower joins and its reset is checked against the store.

Counterexample (desktop-ui plan, "Gaps found against the real wire"): a reset between `turn.started`
and the first stored reply named the previous message, so the turn's prompt went missing; and after a
restart `last_message` was null for a session with rows (the `@example`-style schedule below).
"""

import json
import queue
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule

from hermes.rpc import methods as m
from hermes.rpc.assembly import newest_message
from hermes.rpc.handlers import sessions as session_handlers
from hermes.rpc.live.sessions import Ended, Host, Job, Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.server import Call, Connection
from hermes.rpc.types import Epoch, LiveState, Message, MessageId, RequestId, SessionId, TextPart, ToolCallId
from hermes.store.admissions import Admissions
from hermes.store.catalog import Catalog
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

SESSION = SessionId("s")


class SteppedAgent:
    """A turn body that stores one row per step it is handed, as the agent does: store, then tell."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self.steps: queue.Queue[str] = queue.Queue()
        self.done = threading.Event()
        self.n = 0

    def run(self, job: Job, host: Host) -> Ended:
        store = SessionStore(self.db)
        user = MessageRecord(role="user", content=job.text, timestamp=time.time(), uid=job.request)
        if Catalog(self.db).get(job.session) is None:
            store.create(SessionRecord(
                id=job.session, source="test", model="m", started_at=1.0, cwd="/", profile_name="default",
                user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
                billing_base_url="http://x"), user)
        else:
            store.append(job.session, user)
        host.begin(_message(job.request, "user", job.text), False)
        self.done.set()
        while True:
            step = self.steps.get()
            if step == "end" or job.cancel.is_set:
                return Ended("answered")
            self.n += 1
            uid = MessageId(f"{job.request}-{step}-{self.n}")
            if step == "reply":
                host.message_started(uid)
                host.text(uid, "partial")
                store.append(job.session, MessageRecord(role="assistant", content="done", timestamp=time.time(),
                                                        uid=uid))
            else:
                store.append(job.session, MessageRecord(role="tool", content="ok", timestamp=time.time(), uid=uid,
                                                        tool_call_id=f"c{self.n}", tool_name="terminal"))
            host.committed(_message(uid, "assistant" if step == "reply" else "tool", "done"))
            if step == "tool":
                host.tool_finished(ToolCallId(f"c{self.n}"), "succeeded", uid)
            self.done.set()


def _message(uid: str, role: Any, text: str) -> Message:
    return Message(id=MessageId(uid), role=role, parts=(TextPart(text=text),), created_at=time.time())


class Joiner:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    def deliver(self, text: str) -> None:
        self.frames.append(json.loads(text)["params"])


class ReconnectPoints(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.db = open_state(Path(self.dir.name))
        self.catalog = Catalog(self.db)
        self.generation = 0
        self.sent = 0
        self.users: list[RequestId] = []
        self._boot()

    def _boot(self) -> None:
        self.generation += 1
        self.agent = SteppedAgent(self.db)
        self.streams = Streams(Epoch(f"e{self.generation}"), seed=lambda key: LiveState(
            session=key, turn=None, last_message=newest_message(self.catalog, key)))
        self.live = Live(self.streams, Admissions(self.db), self.agent, epoch=self.generation)

    def _running(self) -> bool:
        return self.live.running(SESSION) is not None

    def _step(self, step: str) -> None:
        self.agent.done.clear()
        self.agent.steps.put(step)
        assert self.agent.done.wait(5)

    @precondition(lambda self: not self._running())
    @rule()
    def send(self) -> None:
        self.sent += 1
        request = RequestId(f"g{self.generation}r{self.sent}")
        self.agent.done.clear()
        self.live.send(m.Send(session=SESSION, request=request, text=f"ask {self.sent}", create=m.NewSession()),
                       lambda key: self.catalog.get(key) is not None)
        assert self.agent.done.wait(5)
        self.users.append(request)

    @precondition(lambda self: self._running())
    @rule(step=st.sampled_from(["reply", "tool"]))
    def store_a_row(self, step: str) -> None:
        self._step(step)

    @precondition(lambda self: self._running())
    @rule()
    def end(self) -> None:
        self.agent.steps.put("end")
        deadline = time.monotonic() + 5
        while self._running():
            assert time.monotonic() < deadline
            time.sleep(0.002)

    @precondition(lambda self: not self._running() and bool(self.users))
    @rule(data=st.data())
    def rewind(self, data: st.DataObject) -> None:
        through = data.draw(st.sampled_from(self.users))
        engine = SimpleNamespace(rewind=lambda key, uid: "text" if SessionStore(self.db).rewind(key, uid) else None)
        services = SimpleNamespace(catalog=self.catalog, live=self.live, engine=engine, streams=self.streams)
        result = session_handlers.rewind(Call(Connection(send=lambda _t: None), services),  # type: ignore[arg-type]
                                         m.Rewind(session=SESSION, through=MessageId(through)))
        assert through not in {row.uid for row in self.catalog.messages(SESSION, before=None, limit=500)[0]}
        assert result.last_message == newest_message(self.catalog, SESSION)
        self.users = [u for u in self.users if MessageId(u) not in result.removed]

    @precondition(lambda self: not self._running())
    @rule()
    def restart(self) -> None:
        self.live.close()
        self._boot()

    @invariant()
    def a_late_joiner_holds_every_stored_row(self) -> None:
        if not hasattr(self, "live"):
            return
        joiner = Joiner()
        self.streams.follow(SESSION, joiner, None, None)
        self.streams.unfollow(SESSION, joiner)
        state = joiner.frames[0]["event"]["state"]
        assert state["last_message"] == newest_message(self.catalog, SESSION)
        turn = state["turn"]
        if turn is not None:  # the live turn's prompt is stored, so the client can place it
            stored = {row.uid for row in self.catalog.messages(SESSION, before=None, limit=500)[0]}
            assert turn["request"] in stored

    def teardown(self) -> None:
        if hasattr(self, "live"):
            self.live.close()
            if self._running():
                self.agent.steps.put("end")
            self.live.join(timeout=5)
            self.db.close()
            self.dir.cleanup()


ReconnectPoints.TestCase.settings = settings(max_examples=40, stateful_step_count=14, deadline=None)
TestReconnectPoints = ReconnectPoints.TestCase


def test_the_reported_schedule() -> None:
    """A reset right after `turn.started` (nothing replied yet), then one after a restart."""
    machine = ReconnectPoints()
    machine.start()
    try:
        machine.send()
        machine.a_late_joiner_holds_every_stored_row()
        machine.end()
        machine.restart()
        machine.a_late_joiner_holds_every_stored_row()
    finally:
        machine.teardown()
