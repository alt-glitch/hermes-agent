"""Harness 32: rapid-fire corrections keep their order, over the real live registry and request ledger. A steer
sent while a turn runs joins that turn at its next tool boundary only when it is at the head of what waits, every
consecutive steer at the head joins together, and a steer behind a queued message waits for that message's turn:
across a session, the order inputs are taken in (a turn started, or a steer joined) is the order they were sent.

The agent is the turn-claim machine's stand-in (tests/property/test_rpc_turn_claim.py) with one more move: at a
boundary the test opens, the running body takes steers through the host as the real engine does after a tool
(`take_steer` until none, then `steer_landed` for each)."""

import threading
import time
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule
from tests.integration.waiting import until
from tests.property.test_rpc_turn_claim import SESSION, World

from hermes.rpc.live.sessions import Ended, Host, Job, Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import Epoch, Message, MessageId, RequestId, TextPart
from hermes.store.admissions import Admissions
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore


class SteeringAgent:
    """Each body stores its user row, then waits until released; at a boundary it takes every steer it is given."""

    def __init__(self, world: World, taken: list[RequestId]) -> None:
        self.world, self.taken = world, taken
        self.gates: dict[str, threading.Event] = {}
        self.boundary = threading.Event()
        self.crossed = threading.Event()
        self.running: str | None = None

    def run(self, job: Job, host: Host) -> Ended:
        world = self.world
        with world.lock:
            self.taken.append(job.request)
            gate = self.gates.setdefault(job.request, threading.Event())
            world.waiting.add(job.request)
        user = MessageRecord(role="user", content=job.text, timestamp=time.time(), uid=job.request)
        store, created = SessionStore(world.db), not world.session_exists()
        if created:
            store.create(SessionRecord(
                id=job.session, source="test", model="m", started_at=1.0, cwd="/", profile_name="default",
                user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
                billing_base_url="http://x"), user)
        else:
            store.append(job.session, user)
        host.begin(Message(id=MessageId(job.request), role="user", parts=(TextPart(text=job.text),),
                           created_at=user.timestamp), created)
        try:
            while not gate.wait(0.005):
                if job.cancel.is_set:
                    return Ended("interrupted")
                if self.boundary.is_set():
                    self.boundary.clear()
                    while (steer := host.take_steer()) is not None:
                        with world.lock:
                            self.taken.append(steer.request)
                        host.steer_landed(steer.request)
                    self.crossed.set()
            return Ended("answered")
        finally:
            with world.lock:
                world.waiting.discard(job.request)


class SteerOrder(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        import tempfile

        self.dir = tempfile.TemporaryDirectory()
        self.world = World(Path(self.dir.name))
        self.sent: list[RequestId] = []
        self.taken: list[RequestId] = []
        self.agent = SteeringAgent(self.world, self.taken)
        self.live = Live(Streams(Epoch("00000001")), Admissions(self.world.db), self.agent, epoch=1)

    def _settle(self) -> None:
        """Until the running body is parked at its gate, or nothing runs and nothing is about to."""
        def parked() -> bool:
            live = self.live.session(SESSION)
            with live.lock:
                claim, starting = live.claim, bool(live.inbox)
            with self.world.lock:
                return claim.job.request in self.world.waiting if claim is not None else not starting
        until(parked, timeout=5, interval=0.002, why="a turn neither parked nor ended")

    @rule(mode=st.sampled_from(["queue", "steer"]))
    def send(self, mode: str) -> None:
        request = RequestId(f"r{len(self.sent)}")
        self.sent.append(request)
        self.live.send(Send(session=SESSION, request=request, text=f"text of {request}", mode=mode,  # type: ignore[arg-type]
                            create=NewSession(source="test")), lambda _session: self.world.session_exists())
        self._settle()

    @precondition(lambda self: hasattr(self, "live"))
    @rule()
    def boundary(self) -> None:
        """The running turn reaches a tool boundary: exactly the steers at the head of what waits join it."""
        live = self.live.session(SESSION)
        with live.lock:
            claim = live.claim
            head = []
            for entry in live.inbox:
                if entry.mode != "steer":
                    break
                head.append(entry.request)
        if claim is None:
            return
        before = len(self.taken)
        self.agent.crossed.clear()
        self.agent.boundary.set()
        assert self.agent.crossed.wait(5), "the body never reached its boundary"
        assert self.taken[before:] == head

    @precondition(lambda self: hasattr(self, "live"))
    @rule()
    def finish(self) -> None:
        claim = self.live.session(SESSION).claim
        if claim is None:
            return
        self.agent.gates.setdefault(claim.job.request, threading.Event()).set()
        until(lambda: self.live.session(SESSION).claim is not claim, timeout=5, interval=0.002, why="never ended")
        self._settle()

    @invariant()
    def taken_in_the_order_sent(self) -> None:
        if hasattr(self, "taken"):
            assert self.taken == self.sent[:len(self.taken)]

    def teardown(self) -> None:
        if hasattr(self, "live"):
            for _ in range(len(self.sent) + 1):
                self.finish()
            assert self.taken == self.sent
            self.live.close()
            self.live.join(timeout=5)
            self.world.db.close()
            self.dir.cleanup()


SteerOrder.TestCase.settings = settings(max_examples=40, stateful_step_count=16, deadline=None)
TestSteerOrder = SteerOrder.TestCase
