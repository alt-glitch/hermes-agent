"""T9 (the busy claim is a shared boolean with many writers) and T10 (a send is delivered at most
once and never silently lost), over the real live registry (`hermes.rpc.live.sessions.Live`) and the real
request ledger on a real `state.db`.

The agent is a stand-in (the formal model's "fake agent", `formal/gateway_session/README.md`,
"Property test"): each turn body stores its user row through the host, then waits at a gate the
test opens. Rules: send (any of a few request ids, any busy mode, repeats included), interrupt,
let the oldest body finish, take back a queued input, and restart the process (a new registry
over the same file, the old one's bodies abandoned) after which the client resends everything it
ever sent, as its journal would.

Invariants: at most one body runs per session at any moment (`OneBusyOwner`); no request id ever
starts a second body, across restarts (T10, at most once); at rest, once the person releases what a
Stop held (`resume`), every request sent and not taken back has run exactly once (never lost).

Baseline counterexample (T9, `TuiClaimOld.cfg`): Stop clears a claim it does not own and a second
body starts; the `@example`-style test below is that schedule: a send, Stop while the body runs,
a second send at once.
"""

import threading
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, precondition, rule
from tests.integration.waiting import until

from hermes.rpc.live.busy import SessionLeases
from hermes.rpc.live.sessions import Ended, Host, Job, Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import Epoch, Message, MessageId, RequestId, SessionId, TextPart, TurnId
from hermes.store.admissions import Admissions, Reused
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

SESSION = SessionId("s")
REQUESTS = [RequestId(f"r{i}") for i in range(5)]


class GatedAgent:
    """Each body stores its user row, then waits until released or stopped."""

    def __init__(self, ledger_owner: World) -> None:
        self.world = ledger_owner
        self.gates: dict[str, threading.Event] = {}

    def run(self, job: Job, host: Host) -> Ended:
        world = self.world
        with world.lock:
            world.running[job.session] += 1
            world.max_running = max(world.max_running, world.running[job.session])
            world.starts[job.request] += 1
            world.instructions[job.request] = job.instructions
            gate = self.gates.setdefault(job.request, threading.Event())
            world.waiting.add(job.request)
        try:
            # As the agent does: store the user row under the request id (creating the session), then begin.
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
            while not gate.wait(0.01):
                if job.cancel.is_set:
                    return Ended("interrupted")
            return Ended("answered")
        finally:
            with world.lock:
                world.running[job.session] -= 1
                world.waiting.discard(job.request)


class World:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.running: Counter[str] = Counter()
        self.max_running = 0
        self.starts: Counter[str] = Counter()
        self.instructions: dict[str, str] = {}
        self.waiting: set[str] = set()
        self.db = open_state(path)

    def session_exists(self) -> bool:
        return self.db.read(lambda c: c.execute("SELECT 1 FROM sessions WHERE id = ?", (SESSION,)).fetchone()) \
            is not None


class TurnClaims(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        import tempfile

        self.dir = tempfile.TemporaryDirectory()
        self.world = World(Path(self.dir.name))
        self.sent: dict[RequestId, str] = {}
        self.withdrawn: set[RequestId] = set()
        self.ended: list[TurnId] = []   # turns that were running when a rule ended or stopped them
        self.generation = 0
        self._boot()

    def _boot(self) -> None:
        self.generation += 1
        epoch = Epoch(f"{self.generation:08x}")
        self.agent = GatedAgent(self.world)
        self.live = Live(Streams(epoch), Admissions(self.world.db), self.agent, epoch=self.generation)
        self.live.orphans()
        self.live.recover()
        self._settle()

    def _settle(self) -> None:
        """Wait until every turn the registry started is parked at its gate, or none runs and none is about to: an
        input that waits unheld with no turn running is being started on another thread (a recovery after a restart,
        the next input after an end), and a rule that reads the claim must not race that start."""
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            live = self.live.session(SESSION)
            with live.lock:
                claim, starting = live.claim, any(not entry.held for entry in live.inbox)
            with self.world.lock:
                parked = claim.job.request in self.world.waiting if claim is not None else not starting
            if parked:
                return
            time.sleep(0.002)
        raise AssertionError("a turn neither parked nor ended")

    def _send(self, request: RequestId, mode: str) -> None:
        text = f"text of {request}"
        try:
            self.live.send(Send(session=SESSION, request=request, text=text, mode=mode,  # type: ignore[arg-type]
                                create=NewSession(source="test")),
                           lambda _session: self.world.session_exists())
        except KeyError:
            return
        self.sent.setdefault(request, text)
        self._settle()

    @rule(request=st.sampled_from(REQUESTS), mode=st.sampled_from(["queue", "steer", "interrupt"]))
    def send(self, request: RequestId, mode: str) -> None:
        self._send(request, mode)

    @rule()
    def interrupt(self) -> None:
        if (claim := self.live.session(SESSION).claim) is not None:
            self.ended.append(claim.turn)
        self.live.interrupt(SESSION, None)
        self._wait_idle_or_parked_after_stop()

    @rule(which=st.integers(0, 3))
    def late_stop(self, which: int) -> None:
        """A Stop that names a turn which already ended (the client saw it running; the reply raced the end), or
        one this process never ran, touches nothing: not the turn running now, not the queue (harness 24)."""
        # The snapshot below must hold still: a turn already stopping (an interrupting send whose input was then taken
        # back) would end between the read and the check. Other rules keep racing a stopping turn (T9's window).
        self._wait_idle_or_parked_after_stop()
        live = self.live.session(SESSION)
        claim = live.claim
        stale = [t for t in self.ended if claim is None or t != claim.turn] + [TurnId("t-never-ran")]
        cancelled = claim is not None and claim.job.cancel.is_set
        queue = [(e.request, e.held) for e in live.inbox]
        assert self.live.interrupt(SESSION, stale[which % len(stale)], hold=True) is None
        assert live.claim is claim
        assert claim is None or claim.job.cancel.is_set == cancelled
        assert [(e.request, e.held) for e in live.inbox] == queue

    def _wait_idle_or_parked_after_stop(self) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            claim = self.live.session(SESSION).claim
            if claim is None or not claim.job.cancel.is_set:
                self._settle()
                return
            time.sleep(0.002)
        raise AssertionError("a stopped turn did not end")

    @rule()
    def finish_running(self) -> None:
        claim = self.live.session(SESSION).claim
        if claim is None:
            return
        self.ended.append(claim.turn)
        self.agent.gates.setdefault(claim.job.request, threading.Event()).set()
        until(lambda: self.live.session(SESSION).claim is not claim, timeout=5, interval=0.002)
        self._settle()

    @rule(request=st.sampled_from(REQUESTS))
    def take_back(self, request: RequestId) -> None:
        if self.live.unqueue(SESSION, request):
            self.withdrawn.add(request)

    @rule()
    def restart(self) -> None:
        """The process dies: its bodies stop wherever they are; the client resends its journal."""
        old = self.live
        old.close()
        old.join(timeout=5)
        self._boot()
        for request in sorted(self.sent):
            if request not in self.withdrawn:
                self._send(request, "queue")

    @invariant()
    def one_body_per_session(self) -> None:
        assert self.world.max_running <= 1

    @invariant()
    def no_request_runs_twice(self) -> None:
        assert all(count <= 1 for count in self.world.starts.values()), self.world.starts

    @precondition(lambda self: hasattr(self, "live"))
    @rule()
    def drain(self) -> None:
        """At rest, once the person releases what a Stop held, every input sent and not taken back has run
        exactly once."""
        for _ in range(len(REQUESTS) * 2 + 2):
            if self.live.session(SESSION).claim is None:
                self.live.resume(SESSION)
                self._settle()
            if self.live.session(SESSION).claim is None:
                break
            self.finish_running()
        missing = {r for r in self.sent if r not in self.withdrawn and self.world.starts[r] != 1}
        assert not missing, (missing, dict(self.world.starts))

    def teardown(self) -> None:
        if hasattr(self, "live"):
            self.live.close()
            self.live.join(timeout=5)
            self.world.db.close()
            self.dir.cleanup()


TurnClaims.TestCase.settings = settings(max_examples=60, stateful_step_count=20, deadline=None)
TestTurnClaims = TurnClaims.TestCase


def test_the_baseline_schedule_stop_then_send_runs_one_body_at_a_time() -> None:
    """TuiClaimOld: a Stop while a body runs, then a send at once. The new body waits for the
    stopped one to end; there is never a second body beside it."""
    machine = TurnClaims()
    machine.start()
    try:
        machine.send(REQUESTS[0], "queue")
        machine.interrupt()
        machine.send(REQUESTS[1], "queue")
        machine.one_body_per_session()
        machine.drain()
        machine.no_request_runs_twice()
    finally:
        machine.teardown()


def test_shutdown_between_finish_and_promotion_releases_the_session_for_recovery() -> None:
    """Stop while the session header is being refreshed after TurnFinished."""
    machine = TurnClaims()
    machine.start()
    registry = machine.live
    leases = SessionLeases(machine.world.path)
    registry.leases = leases
    refreshing = threading.Event()
    resume = threading.Event()

    def describe(_key: SessionId) -> None:
        refreshing.set()
        assert resume.wait(10)

    try:
        machine.send(REQUESTS[0], "queue")
        until(machine.world.session_exists, timeout=5, interval=0.002)
        machine.send(REQUESTS[1], "queue")
        assert [row.request for row in registry.ledger.queued()] == [REQUESTS[1]]
        registry.describe = describe
        machine.agent.gates[REQUESTS[0]].set()
        assert refreshing.wait(5)
        closing = threading.Thread(target=registry.close)
        closing.start()
        until(lambda: registry.closed, timeout=5, interval=0.002)
        resume.set()
        closing.join(5)
        assert not closing.is_alive()
        registry.join(timeout=5)
        assert registry.session(SESSION).lease is None
        assert machine.world.starts == {REQUESTS[0]: 1}

        # The next owner recovers from SQLite with no client resend.
        machine.agent = GatedAgent(machine.world)
        machine.live = Live(Streams(Epoch("00000002")), Admissions(machine.world.db),
                            machine.agent, epoch=2, leases=leases)
        machine.live.orphans()
        machine.live.recover()
        machine._settle()
        machine.drain()
        assert machine.world.starts == {REQUESTS[0]: 1, REQUESTS[1]: 1}
        assert not machine.live.ledger.queued()
        assert machine.live.session(SESSION).lease is None
    finally:
        resume.set()
        machine.teardown()


def test_turn_instructions_survive_recovery_and_belong_to_the_request() -> None:
    machine = TurnClaims()
    machine.start()
    try:
        machine.send(REQUESTS[0], "queue")
        original = Send(session=SESSION, request=REQUESTS[1], text="Translate.", instructions="French only.")
        changed = replace(original, instructions="German only.")

        def exists(_session: SessionId) -> bool:
            return machine.world.session_exists()

        assert machine.live.send(original, exists).status == "queued"
        with pytest.raises(Reused):
            machine.live.send(changed, exists)
        machine.restart()
        assert machine.world.instructions == {REQUESTS[0]: "", REQUESTS[1]: "French only."}
        assert machine.live.send(original, exists).duplicate
        with pytest.raises(Reused):
            machine.live.send(changed, exists)
        machine.finish_running()
        with pytest.raises(Reused):
            machine.live.send(changed, exists)
        machine.no_request_runs_twice()
    finally:
        machine.teardown()
