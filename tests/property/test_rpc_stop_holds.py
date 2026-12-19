"""Harness invariant 33 (a person's Stop holds the queue), over the real live registry
(`hermes.rpc.live.sessions.Live`) and the real request ledger on a real `state.db`, with the claim tests' gated
stand-in agent (`tests/property/test_rpc_turn_claim.py`).

The operator's rule (plans/core-v1.md, lead 2026-12-13 23:20): Stop never discards and never runs what was
queued. Each queued input is Queued; a Stop holds it (every queued input with `hold`, a leftover steer always);
a held input runs only after the person releases it (`resume`) and is otherwise only removed; input sent after
the Stop runs first; what is held stays held across a restart of the server, whether the client resends its
journal or not. `main` holds in memory and lets new input release the hold (gateway/session_queue_hold.py,
c8e16b4d52); REASONS.md has the row.

Rules: send (queue or steer, with or without `hold`), Stop (with or without `hold`), let the running body
finish, take back a queued input, resume, restart (resending the journal or not). The model of what is held is
kept here from the rules alone, and the registry must agree with it after every step.
"""

import tempfile
import threading
import time
from pathlib import Path

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule
from tests.integration.waiting import until
from tests.property.test_rpc_turn_claim import REQUESTS, SESSION, GatedAgent, World

from hermes.rpc.live.sessions import Ended, Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import Epoch, Message, MessageId, RequestId, TextPart
from hermes.store.admissions import Admissions
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore


class StopHolds(RuleBasedStateMachine):
    @initialize()
    def start(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.world = World(Path(self.dir.name))
        self.sent: set[RequestId] = set()
        self.withdrawn: set[RequestId] = set()
        self.held: set[RequestId] = set()       # what the person's Stops held and they have not released
        self.generation = 0
        self._boot(resend=False)

    # The registry, the way a server runs it.

    def _boot(self, *, resend: bool) -> None:
        self.generation += 1
        self.agent = GatedAgent(self.world)
        self.live = Live(Streams(Epoch(f"{self.generation:08x}")), Admissions(self.world.db), self.agent,
                         epoch=self.generation)
        self.live.orphans()
        if resend:   # a host that kept its inputs resends them in the order they arrived, then recovers the rest
            for request in sorted(self.sent - self.withdrawn):
                self._deliver(request, "queue", hold=False)
        self.live.recover()
        self._settle()

    def _settle(self) -> None:
        """Wait until every turn the registry started is parked at its gate (or none runs)."""
        def parked() -> bool:
            claim = self.live.session(SESSION).claim
            with self.world.lock:
                return claim is None or claim.job.request in self.world.waiting

        until(parked, timeout=5, interval=0.002)

    def _deliver(self, request: RequestId, mode: str, *, hold: bool) -> None:
        try:
            send = Send(session=SESSION, request=request, text=f"text of {request}", mode=mode,  # type: ignore[arg-type]
                        create=NewSession(source="test"), hold=hold)
            self.live.send(send, lambda _session: self.world.session_exists())
        except KeyError:
            return
        self._settle()

    def _inbox(self) -> list[tuple[RequestId, str, bool]]:
        live = self.live.session(SESSION)
        with live.lock:
            return [(e.request, e.mode, e.held) for e in live.inbox if e.note is None and not e.completion]

    def _running(self) -> RequestId | None:
        claim = self.live.session(SESSION).claim
        return claim.job.request if claim is not None else None

    # Rules.

    @rule(request=st.sampled_from(REQUESTS), mode=st.sampled_from(["queue", "steer"]), hold=st.booleans())
    def send(self, request: RequestId, mode: str, hold: bool) -> None:
        new = request not in self.sent and request not in self.withdrawn
        idle = self._running() is None
        joins = hold and bool(self.held)
        self._deliver(request, mode, hold=hold)
        if not new:
            return
        self.sent.add(request)
        if joins:
            self.held.add(request)        # `/queue <prompt>` while held: it waits with them
        elif idle:
            assert self._running() == request, "input sent after a Stop runs first, before what is held"

    @rule(hold=st.booleans())
    def stop(self, hold: bool) -> None:
        if self._running() is not None:
            self.held |= {r for r, mode, held in self._inbox() if not held and (hold or mode == "steer")}
        self.live.interrupt(SESSION, None, hold=hold)

        def ended() -> bool:
            claim = self.live.session(SESSION).claim
            return claim is None or not claim.job.cancel.is_set

        until(ended, timeout=5, interval=0.002)
        self._settle()

    @rule()
    def finish_running(self) -> None:
        claim = self.live.session(SESSION).claim
        if claim is None:
            return
        self.agent.gates.setdefault(claim.job.request, threading.Event()).set()
        until(lambda: self.live.session(SESSION).claim is not claim, timeout=5, interval=0.002)
        self._settle()

    @rule(request=st.sampled_from(REQUESTS))
    def take_back(self, request: RequestId) -> None:
        if self.live.unqueue(SESSION, request):
            self.withdrawn.add(request)
            self.held.discard(request)

    @rule()
    def resume(self) -> None:
        self.held.clear()
        self.live.resume(SESSION)
        self._settle()

    @rule(resend=st.booleans())
    def restart(self, resend: bool) -> None:
        """The server dies with its bodies wherever they are; the next one starts over the same file."""
        old = self.live
        old.close()
        old.join(timeout=5)
        self._boot(resend=resend)

    # What must hold after every step.

    @invariant()
    def the_registry_holds_exactly_what_the_person_held(self) -> None:
        if hasattr(self, "live"):
            assert {r for r, _mode, held in self._inbox() if held} == self.held

    @invariant()
    def nothing_held_ever_starts(self) -> None:
        if hasattr(self, "world"):
            assert not {r for r in self.held if self.world.starts[r]}, (self.held, dict(self.world.starts))

    @invariant()
    def one_body_and_no_request_twice(self) -> None:
        if hasattr(self, "world"):
            assert self.world.max_running <= 1
            assert all(count <= 1 for count in self.world.starts.values()), self.world.starts

    def drain(self) -> None:
        """Release everything and let it run: every input sent and not taken back ran exactly once."""
        for _ in range(len(REQUESTS) * 2 + 2):
            self.resume()
            if self._running() is None:
                break
            self.finish_running()
        missing = {r for r in self.sent - self.withdrawn if self.world.starts[r] != 1}
        assert not missing, (missing, dict(self.world.starts))

    def teardown(self) -> None:
        if hasattr(self, "live"):
            try:
                self.drain()
            finally:
                self.live.close()
                self.live.join(timeout=5)
                self.world.db.close()
                self.dir.cleanup()


StopHolds.TestCase.settings = settings(max_examples=60, stateful_step_count=20, deadline=None)
TestStopHolds = StopHolds.TestCase


def _machine() -> StopHolds:
    machine = StopHolds()
    machine.start()
    return machine


def test_a_steer_left_at_a_stop_is_held_and_new_input_runs_before_it() -> None:
    """The schedule the claim tests never drew: a steer waiting when the person stops."""
    m = _machine()
    try:
        m.send(REQUESTS[0], "queue", hold=False)
        m.send(REQUESTS[1], "steer", hold=False)
        m.stop(hold=False)
        assert m._inbox() == [(REQUESTS[1], "steer", True)] and m._running() is None
        m.send(REQUESTS[2], "queue", hold=False)
        assert m._running() == REQUESTS[2] and m.world.starts[REQUESTS[1]] == 0
        m.finish_running()
        assert m._running() is None and m._inbox() == [(REQUESTS[1], "steer", True)]
    finally:
        m.teardown()


def test_what_a_stop_held_stays_held_across_a_restart_without_a_resend() -> None:
    m = _machine()
    try:
        m.send(REQUESTS[0], "queue", hold=False)
        m.send(REQUESTS[1], "queue", hold=False)
        m.send(REQUESTS[2], "queue", hold=False)
        m.stop(hold=True)
        m.restart(resend=False)
        assert m._running() is None and m._inbox() == [(REQUESTS[1], "queue", True), (REQUESTS[2], "queue", True)]
        m.restart(resend=True)
        assert m._running() is None and m.world.starts[REQUESTS[1]] == 0
        m.resume()
        assert m._running() == REQUESTS[1]
    finally:
        m.teardown()


# The two schedules `formal/held_queue` found (`HeldQueueGap_Taken.cfg`, `HeldQueueGap_Orphans.cfg`): what a
# person's Stop held runs by itself after the process dies.

class SteerTakingAgent(GatedAgent):
    """A body that, when told, takes the steer at the inbox head (`TurnHost.take_steer`, as the engine does when a
    tool finishes) and then works on until released, however long a stop takes it (a tool slow to stop). It hands
    back what it took and did not land when it ends (`steers_returned`, as `_Relay.pushed` is)."""

    def __init__(self, world: World) -> None:
        super().__init__(world)
        self.take = threading.Event()
        self.taken: list[tuple[RequestId, str]] = []

    def run(self, job, host):  # type: ignore[no-untyped-def]
        world = self.world
        with world.lock:
            world.starts[job.request] += 1
            gate = self.gates.setdefault(job.request, threading.Event())
            world.waiting.add(job.request)
        try:
            user = MessageRecord(role="user", content=job.text, timestamp=time.time(), uid=job.request)
            store = SessionStore(world.db)
            created = not world.session_exists()
            if created:
                store.create(SessionRecord(
                    id=job.session, source="test", model="m", started_at=1.0, cwd="/", profile_name="default",
                    user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
                    billing_base_url="http://x"), user)
            else:
                store.append(job.session, user)
            host.begin(Message(id=MessageId(job.request), role="user", parts=(TextPart(text=job.text),),
                               created_at=user.timestamp), created)
            self.take.wait(5)
            if (taken := host.take_steer()) is not None:
                self.taken.append(taken)
            gate.wait(10)
            host.steers_returned(self.taken)
            return Ended("interrupted" if job.cancel.is_set else "answered")
        finally:
            with world.lock:
                world.waiting.discard(job.request)


def _send(live: Live, world: World, request: RequestId, mode: str = "queue") -> None:
    live.send(Send(session=SESSION, request=request, text=f"text of {request}", mode=mode,  # type: ignore[arg-type]
                   create=NewSession(source="test")), lambda _session: world.session_exists())


def _held(live: Live) -> list[RequestId]:
    session = live.session(SESSION)
    with session.lock:
        return [e.request for e in session.inbox if e.held]


def test_a_steer_the_turn_took_stays_held_when_the_process_dies_while_the_turn_stops(tmp_path: Path) -> None:
    """Stop lands after the running turn took a steer at a tool boundary and before it handed it back; the process
    dies in between (killed while a tool was slow to stop). The steer was never a turn of its own and the person
    stopped: the next process must hold it, not run it."""
    world = World(tmp_path)
    first = SteerTakingAgent(world)
    old = Live(Streams(Epoch("00000001")), Admissions(world.db), first, epoch=1)
    old.orphans()
    old.recover()
    new: Live | None = None
    try:
        _send(old, world, REQUESTS[0])
        until(lambda: REQUESTS[0] in world.waiting, timeout=5, interval=0.002)
        _send(old, world, REQUESTS[1], "steer")
        first.take.set()
        until(lambda: bool(first.taken), timeout=5, interval=0.002)
        old.interrupt(SESSION, None)          # the person's Stop, while the body still holds the steer
        new = Live(Streams(Epoch("00000002")), Admissions(world.db), GatedAgent(world), epoch=2)
        new.orphans()                         # the old process is gone: the next one boots over the same file
        new.recover()
        assert world.starts[REQUESTS[1]] == 0, "the stopped steer ran as a turn of its own after the restart"
        assert _held(new) == [REQUESTS[1]]
    finally:
        first.gates[REQUESTS[0]].set()
        old.close()
        old.join(timeout=5)
        if new is not None:
            for gate in list(new.engine.gates.values()):  # type: ignore[attr-defined]
                gate.set()
            new.close()
            new.join(timeout=5)
        world.db.close()


def test_a_held_input_stays_held_when_another_is_taken_back_before_recovery(tmp_path: Path) -> None:
    """A host that resends what it kept before `recover` (the messaging gateway's replay) adopts one held input,
    and it is taken back (a run cancelled over the API) before `recover` adopts the rest. The other held input
    must stay held: writing the holds from the inbox alone forgot it, and `recover` started it."""
    world = World(tmp_path)
    agent = GatedAgent(world)
    old = Live(Streams(Epoch("00000001")), Admissions(world.db), agent, epoch=1)
    old.orphans()
    old.recover()
    new: Live | None = None
    try:
        for request in REQUESTS[:3]:
            _send(old, world, request)
        until(lambda: REQUESTS[0] in world.waiting, timeout=5, interval=0.002)
        old.interrupt(SESSION, None, hold=True)
        until(lambda: old.session(SESSION).claim is None, timeout=5, interval=0.002)
        assert _held(old) == REQUESTS[1:3]
        old.close()
        old.join(timeout=5)
        new = Live(Streams(Epoch("00000002")), Admissions(world.db), GatedAgent(world), epoch=2)
        new.orphans()
        _send(new, world, REQUESTS[1])        # the host's resend adopts it, held
        assert _held(new) == [REQUESTS[1]]
        assert new.cancel_request(SESSION, REQUESTS[1])
        new.recover()
        assert world.starts[REQUESTS[2]] == 0, "a held input ran by itself after another was taken back"
        assert _held(new) == [REQUESTS[2]]
    finally:
        old.close()
        old.join(timeout=5)
        if new is not None:
            for gate in list(new.engine.gates.values()):  # type: ignore[attr-defined]
                gate.set()
            new.close()
            new.join(timeout=5)
        world.db.close()


class LateRowAgent(GatedAgent):
    """A body slow to store its conversation's first row (its system prompt still being built): it waits on `row`."""

    def __init__(self, world: World) -> None:
        super().__init__(world)
        self.row = threading.Event()

    def run(self, job, host):  # type: ignore[no-untyped-def]
        self.row.wait(5)
        return super().run(job, host)


def test_an_input_queued_before_the_conversation_had_its_first_row_survives_a_restart(tmp_path: Path) -> None:
    """The person sends twice into a new conversation, the second before the first turn stored the conversation's
    row; the process then stops without the client resending. The queued input must run in the next process, as one
    queued after the row does (seen as an empty inbox after a restart in the stop-holds machine under load)."""
    world = World(tmp_path)
    agent = LateRowAgent(world)
    old = Live(Streams(Epoch("00000001")), Admissions(world.db), agent, epoch=1)
    old.orphans()
    old.recover()
    new: Live | None = None
    try:
        _send(old, world, REQUESTS[0])
        _send(old, world, REQUESTS[1])
        assert not world.session_exists(), "the schedule needs the second send before the first row"
        agent.row.set()
        until(world.session_exists, timeout=5, interval=0.002)
        old.close()
        old.join(timeout=5)
        new = Live(Streams(Epoch("00000002")), Admissions(world.db), GatedAgent(world), epoch=2)
        new.orphans()
        new.recover()
        until(lambda: REQUESTS[1] in world.waiting, timeout=5, interval=0.002)
        assert world.starts[REQUESTS[1]] == 1
    finally:
        agent.row.set()
        old.close()
        old.join(timeout=5)
        if new is not None:
            for gate in list(new.engine.gates.values()):  # type: ignore[attr-defined]
                gate.set()
            new.close()
            new.join(timeout=5)
        world.db.close()


def test_what_a_stop_held_before_the_conversation_had_its_first_row_stays_held_across_a_restart(
        tmp_path: Path) -> None:
    """The schedule the stop-holds machine drew under load: three sends into a new conversation, the later two
    before the first turn stored the conversation's row, then a Stop that holds them and a restart without a
    resend. Both stay held and neither runs."""
    world = World(tmp_path)
    agent = LateRowAgent(world)
    old = Live(Streams(Epoch("00000001")), Admissions(world.db), agent, epoch=1)
    old.orphans()
    old.recover()
    new: Live | None = None
    try:
        for request in REQUESTS[:3]:
            _send(old, world, request)
        assert not world.session_exists(), "the schedule needs the later sends before the first row"
        old.interrupt(SESSION, None, hold=True)
        agent.row.set()
        until(lambda: old.session(SESSION).claim is None, timeout=5, interval=0.002)
        assert _held(old) == REQUESTS[1:3]
        old.close()
        old.join(timeout=5)
        new = Live(Streams(Epoch("00000002")), Admissions(world.db), GatedAgent(world), epoch=2)
        new.orphans()
        new.recover()
        assert _held(new) == REQUESTS[1:3]
        assert world.starts[REQUESTS[1]] == 0 and world.starts[REQUESTS[2]] == 0
    finally:
        agent.row.set()
        old.close()
        old.join(timeout=5)
        if new is not None:
            for gate in list(new.engine.gates.values()):  # type: ignore[attr-defined]
                gate.set()
            new.close()
            new.join(timeout=5)
        world.db.close()
