"""A platform whose connection flaps, over the real gateway runtime (`hermes.gateway.process.assembly`):
the supervisor, the durable ledger, the router, `hermes.rpc`'s live registry on a real `state.db`,
the feeds and the write lanes, with the loopback platform as the platform (it keeps each message
until the gateway has taken it, refuses writes while its connection is down, and can be told to
fail connects or to drop). Only the agent is scripted: a turn parks until the test releases it,
then answers `echo:<text>`. Time is the loop's own clock, which the test moves forward
(`SkipLoop`), so a backoff of a minute costs nothing.

GD-04/GD-11 (one message, one turn, through drops and redeliveries), GD-06 (an answer whose send
left as the connection died is shown once, or again marked "(possible duplicate)", never lost),
and the supervisor's backoff (no hot loop: attempts per unit of time bounded by the schedule;
liveness: a platform that is back is reconnected within the ceiling).

Rules: a user sends a message; a user sends one whose acknowledgement the drop cuts off (the
platform hands it over again); the connection drops mid-listen; the next connects fail; the next
send leaves and the connection dies before its answer (it landed, or it did not); a parked turn
answers; time passes.

Invariants: no message runs twice; no answer is shown twice unmarked, and a marked copy only
follows a write whose fate was unknown; two connect attempts are never closer than the backoff
allows after the failures before them. At rest (the platform healthy, every turn released, the
ceiling waited out): every message ran exactly once, every answer is in the chat.

Counterexample before the fix (`_refs/tmp/gateway-robust/broken/flap-before.txt`): send, drop,
release: the answer was refused while the platform was down, then "delivery failed" was refused
too, and the user never heard the answer (`test_answer_ready_while_down_is_shown_after_reconnect`).
"""

import asyncio
import contextlib
import itertools
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, Outcome, Sender, SendResult
from hermes.gateway.delivery.writes import POSSIBLE_DUPLICATE
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.gateway.process.assembly import Running, start, stop
from hermes.gateway.process.supervisor import Backoff
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import Message, MessageId, TextPart
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

CHATS = ("a", "b")
POLICY = Backoff()


class SkipLoop(asyncio.SelectorEventLoop):
    """An event loop whose clock the test can move forward: timers fire as if time had passed."""

    skipped = 0.0

    def time(self) -> float:
        return super().time() + self.skipped


class Agent:
    """Each turn stores its user row, parks until released, then answers `echo:<text>`."""

    def __init__(self, home: Path) -> None:
        self.db = open_state(home)
        self.lock = threading.Lock()
        self.starts: Counter[str] = Counter()
        self.gates: dict[str, threading.Event] = {}
        self.parked: list[str] = []
        self.answered: list[str] = []
        self.running = 0

    def run(self, job: Job, host: Host) -> Ended:
        with self.lock:
            self.starts[job.text] += 1
            gate = self.gates.setdefault(job.text, threading.Event())
            self.running += 1
        try:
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
            with self.lock:
                self.parked.append(job.text)
            while not gate.wait(0.005):
                if job.cancel.is_set:
                    return Ended("interrupted")
            answer, uid = f"echo:{job.text}", f"a-{job.request}"
            store.append(job.session, MessageRecord(role="assistant", content=answer, timestamp=time.time(), uid=uid))
            host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text=answer),),
                                   created_at=time.time()))
            with self.lock:
                self.answered.append(job.text)
            return Ended("answered")
        finally:
            with self.lock:
                self.running -= 1
                if job.text in self.parked:
                    self.parked.remove(job.text)

    def settled(self) -> bool:
        with self.lock:
            return self.running == len(self.parked)


def _inbound(chat: str, message: str, text: str) -> Inbound:
    return Inbound(chat=ChatRef("loopback", chat, ChatType.DM), sender=Sender(id="u"), message_id=message, text=text,
                   at=0.0)


class Flapping(RuleBasedStateMachine):
    @initialize()
    def boot(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.loop = SkipLoop()
        self.ids = itertools.count(1)
        self.sent: list[str] = []
        self.unknown_writes = 0
        self.script: list[str] = []   # how the next sends fare: "landed" / "lost" (and the connection drops)
        self.agent = Agent(root / "home")
        self.adapter = LoopbackAdapter(bot="bot", fate=self._fate)
        home = Home.at(root / "home")
        environ = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(root / "locks")}
        tree = {"loopback": {"home_channel": "home"},
                "display": {"busy_input_mode": "queue", "busy_ack_enabled": False}}
        self.running: Running = self.loop.run_until_complete(
            start(home, environ, tree, {"loopback": {}}, engine=self.agent, adapters={"loopback": self.adapter}))
        self._settle()

    def _fate(self, op: str, _out: Outbound) -> Outcome | SendResult | None:
        if op != "send" or not self.script:
            return None
        kind = self.script.pop(0)
        self.unknown_writes += 1
        self.adapter.drop()
        return SendResult.unknown("landed") if kind == "landed" else Outcome.UNKNOWN

    def _settle(self) -> None:
        """Until nothing moves: every message the platform holds was handed over (or the link is
        down), every message not yet run waits behind a parked turn of its chat, and every event
        and write was handled."""
        async def quiet() -> None:
            runtime, stable = self.running.runtime, 0
            deadline = time.monotonic() + 20
            while stable < 5:
                assert time.monotonic() < deadline, "the gateway never settled"
                await asyncio.sleep(0.004)
                with self.agent.lock:
                    started = {part for text in self.agent.starts for part in text.split("\n")}
                    blocked = {text.split("/")[0] for text in self.agent.parked}
                waiting = [t for t in self.sent if t not in started and t.split("/")[0] not in blocked]
                # while the platform is down a reply waits for the reconnect (its chain and feed stay busy)
                moving = bool(runtime.chains) or any(not f.queue.empty() for f in runtime.feeds.values())
                idle = self.agent.settled() and not runtime.bursts.held and (
                    self.adapter.down or (self.adapter.idle and not waiting and not moving))
                stable = stable + 1 if idle else 0
        self.loop.run_until_complete(quiet())

    def _skip(self, seconds: float) -> None:
        self.loop.skipped += seconds
        self._settle()

    @rule(chat=st.sampled_from(CHATS), unacked=st.booleans())
    def send(self, chat: str, unacked: bool) -> None:
        message = str(next(self.ids))
        text = f"{chat}/{message}"
        self.sent.append(text)
        if unacked:
            self.adapter.drop(lose_ack=True)
        self.adapter.deliver(_inbound(chat, message, text))
        self._settle()

    @rule()
    def drop(self) -> None:
        self.adapter.drop()
        self._settle()

    @rule(failures=st.integers(1, 8))
    def refuse_connects(self, failures: int) -> None:
        self.adapter.connect_failures = failures
        self.adapter.drop()
        self._settle()

    @rule(kind=st.sampled_from(["landed", "lost"]))
    def next_send_dies_in_flight(self, kind: str) -> None:
        self.script.append(kind)

    @rule()
    def release(self) -> None:
        with self.agent.lock:
            # a merged turn's text is its messages joined by newlines: it is as old as its first
            parked = sorted(self.agent.parked, key=lambda t: int(t.split("\n")[0].split("/")[1]))
        if parked:
            self.agent.gates[parked[0]].set()
            self._settle()

    @rule(seconds=st.sampled_from([0.5, 2.0, 7.0, 30.0, 70.0]))
    def wait(self, seconds: float) -> None:
        self._skip(seconds)

    # --- invariants -----------------------------------------------------------------------------

    @invariant()
    def a_message_runs_at_most_once(self) -> None:
        ran = Counter(part for text in self.agent.starts.elements() for part in text.split("\n"))
        assert all(n == 1 for n in ran.values()), ran

    @invariant()
    def no_answer_twice_unmarked(self) -> None:
        shown = [m.text for m in self.adapter.chat.messages.values()]
        unmarked = Counter(t for t in shown if t.startswith("echo:"))
        assert all(n == 1 for n in unmarked.values()), shown
        if any(t.startswith(POSSIBLE_DUPLICATE) for t in shown):
            assert self.unknown_writes > 0, shown

    @invariant()
    def connects_follow_the_backoff(self) -> None:
        attempts = self.adapter.connects
        failures = 0
        for (before, ok), (after, _ok) in itertools.pairwise(attempts):
            failures = 0 if ok else failures + 1
            floor = min(POLICY.first * 2 ** max(failures - 1, 0), POLICY.ceiling) * (1 - POLICY.jitter)
            assert after - before >= floor - 1e-6, (attempts, failures, floor)

    def teardown(self) -> None:
        if not hasattr(self, "loop"):
            return
        try:
            self.adapter.connect_failures = 0
            self.script.clear()
            for _ in range(64):
                self._skip(POLICY.ceiling * (1 + POLICY.jitter))
                with self.agent.lock:
                    parked = list(self.agent.parked)
                    ran = {part for text in self.agent.starts for part in text.split("\n")}
                if not parked and not self.adapter.down and ran >= set(self.sent):
                    break
                for text in parked:
                    self.agent.gates[text].set()
            assert not self.adapter.down, "the platform was healthy but never reconnected"
            ran = Counter(part for text in self.agent.starts.elements() for part in text.split("\n"))
            assert set(ran) == set(self.sent), (self.sent, ran)
            shown = {t.removeprefix(POSSIBLE_DUPLICATE) for t in (m.text for m in self.adapter.chat.messages.values())}
            for text in self.agent.answered:
                assert f"echo:{text}" in shown, (text, shown)
        finally:
            with contextlib.suppress(Exception):
                self.loop.run_until_complete(stop(self.running))
                self.running.runtime.app.services.live.join(timeout=5)
            self.agent.db.close()
            self.loop.close()
            self.dir.cleanup()


TestFlapping = Flapping.TestCase
TestFlapping.settings = settings(max_examples=30, stateful_step_count=12, deadline=None)


def test_answer_ready_while_down_is_shown_after_reconnect() -> None:
    """The answer is ready while the platform is down: it waits for the reconnect and is shown
    once (before: refused, then "delivery failed" refused too; the user heard nothing)."""
    machine = Flapping()
    machine.boot()
    machine.send(chat="a", unacked=False)
    machine.drop()
    machine.release()
    machine.teardown()


def test_a_merged_turn_is_released_in_its_place() -> None:
    """Two messages sent while a turn runs join as one turn (`a/2\na/3`): the release rule orders the parked
    turns by their first message (Hypothesis found `int('2\na')` here, the oracle's own bug)."""
    machine = Flapping()
    machine.boot()
    machine.send(chat="a", unacked=True)
    machine.wait(seconds=0.5)
    machine.send(chat="a", unacked=False)
    machine.send(chat="a", unacked=False)
    machine.wait(seconds=0.5)
    machine.release()
    machine.release()
    machine.teardown()


def test_answer_ready_during_a_long_outage_is_shown_after_reconnect() -> None:
    """The platform stays down longer than a write's own retries last (six refused connects, about a
    minute): the answer waits for the reconnect instead of spending its attempts on the outage."""
    machine = Flapping()
    machine.boot()
    machine.send(chat="a", unacked=False)
    machine.refuse_connects(failures=6)
    machine.release()
    for _ in range(3):   # the outage outlasts the write's own retries (1 s, then 4 s)
        machine.wait(seconds=7.0)
    machine.teardown()


def test_send_lost_as_the_connection_died_is_shown_marked() -> None:
    """The answer's send left and the connection died before its answer, and it did not land:
    after the reconnect it is sent again, marked as a possible duplicate (before: lost)."""
    machine = Flapping()
    machine.boot()
    machine.send(chat="a", unacked=False)
    machine.next_send_dies_in_flight(kind="lost")
    machine.release()
    machine.teardown()


def test_a_message_whose_ack_was_cut_runs_once() -> None:
    """Admitted, then the connection died before the platform heard: it is handed over again
    after the reconnect and runs once (GD-04)."""
    machine = Flapping()
    machine.boot()
    machine.send(chat="a", unacked=True)
    machine.wait(seconds=2.0)
    machine.release()
    machine.a_message_runs_at_most_once()
    machine.teardown()
