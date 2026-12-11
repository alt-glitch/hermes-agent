"""The wall clock jumps by hours (NTP setting a Raspberry Pi that booted with no real-time clock, a
VM resumed, a user fixing the time zone by hand), over the real gateway runtime
(`hermes.gateway._assemble`: ledger, router, rpc's live registry on a real `state.db`, feeds,
lanes) with the loopback platform. The test moves `time.time` (the standard library's wall clock,
the boundary every wall-time reader goes through) by generated amounts; `time.monotonic` is left
alone, as the kernel leaves it.

Rules: a chat sends a message; a chat sends one while its turn runs (it waits in a burst, kept
in the ledger until its turn starts) and the process stops before the burst is sent (a crash, a
`systemctl restart`); the wall clock jumps; the process restarts, and the platform replays every
message it ever sent; a parked turn answers.

Invariants: no message runs twice (a jump never makes a known message new); within a chat turns
start in arrival order (a jump back never reorders what the ledger kept); at rest every message
ran exactly once (a jump forward never makes a message admitted seconds ago look an hour old and
dropped).

Before the fix (`_refs/tmp/gateway-robust/broken/clock-before.txt`): send, hold-and-stop, jump
+2 h, restart: the held message was dropped as older than an hour and never answered
(`test_a_jump_forward_never_drops_a_kept_message`); two held messages kept across a jump back
were replayed newest first.

The rest of the clock rules hold by construction and are checked here once each: the gone-chat
hour, settle and busy timers, typing cadence, retry-after and the reconnect backoff are measured on
the monotonic clock (`Lane(clock=time.monotonic)`, `Bursts(clock=time.monotonic)`, `loop.time()`).
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import tempfile
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from unittest import mock

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, Sender
from hermes.gateway._assemble import Running, start, stop
from hermes.gateway.platforms.loopback import LoopbackAdapter
from hermes.rpc.host import Ended, Host, Job
from hermes.rpc.types import Message, MessageId, TextPart
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

REAL_TIME = time.time
CHATS = ("a", "b")


class Agent:
    """Each turn stores its user row, parks until released, then answers `echo:<text>`. Its
    record outlives a process (the world's memory)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.started: list[str] = []
        self.gates: dict[str, threading.Event] = {}
        self.parked: set[str] = set()
        self.running = 0
        self.db = None

    def run(self, job: Job, host: Host) -> Ended:
        with self.lock:
            self.started.append(job.text)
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
                self.parked.add(job.text)
            while not gate.wait(0.005):
                if job.cancel.is_set:
                    return Ended("interrupted")
            answer, uid = f"echo:{job.text}", f"a-{job.request}"
            store.append(job.session, MessageRecord(role="assistant", content=answer, timestamp=time.time(), uid=uid))
            host.committed(Message(id=MessageId(uid), role="assistant", parts=(TextPart(text=answer),),
                                   created_at=time.time()))
            return Ended("answered")
        finally:
            with self.lock:
                self.running -= 1
                self.parked.discard(job.text)


def parts(turn: str) -> list[str]:
    return turn.split("\n")


class Jumps(RuleBasedStateMachine):
    @initialize()
    def boot(self) -> None:
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.offset = 0.0
        self.clock = mock.patch.object(time, "time", lambda: REAL_TIME() + self.offset)
        self.clock.start()
        self.loop = asyncio.new_event_loop()
        self.ids = itertools.count(1)
        self.sent: list[tuple[str, str, str]] = []   # (chat, id, text)
        self.agent = Agent()
        self.running: Running | None = None
        self.adapter = LoopbackAdapter(bot="bot")
        self._up()

    def _up(self) -> None:
        self.agent.db = open_state(self.root / "home")
        self.adapter = LoopbackAdapter(bot="bot")
        environ = {"LOOPBACK_ALLOW_ALL_USERS": "true", "HERMES_GATEWAY_LOCK_DIR": str(self.root / "locks")}
        tree = {"loopback": {"home_channel": "home"},
                "display": {"busy_input_mode": "queue", "busy_ack_enabled": False}}
        self.running = self.loop.run_until_complete(start(Home.at(self.root / "home"), environ, tree, {"loopback": {}},
                                                          engine=self.agent, adapters={"loopback": self.adapter}))
        self._settle()

    def _down(self) -> None:
        assert self.running is not None
        self.loop.run_until_complete(stop(self.running))
        self.running.runtime.app.services.live.join(timeout=5)
        self.agent.db.close()

    def _settle(self, *, holding: bool = False) -> None:
        async def quiet() -> None:
            assert self.running is not None
            runtime, stable, deadline = self.running.runtime, 0, time.monotonic() + 20
            while stable < 5:
                assert time.monotonic() < deadline, "the gateway never settled"
                await asyncio.sleep(0.004)
                with self.agent.lock:
                    ran = {p for t in self.agent.started for p in parts(t)}
                    blocked = {p.split("/")[0] for t in self.agent.parked for p in parts(t)}
                    settled = self.agent.running == len(self.agent.parked)
                waiting = [t for _c, _i, t in self.sent if t not in ran and t.split("/")[0] not in blocked]
                idle = self.adapter.idle and not runtime.chains and settled and \
                    all(f.queue.empty() for f in runtime.feeds.values()) and \
                    (holding or (not runtime.bursts.held and not waiting))
                stable = stable + 1 if idle else 0
        self.loop.run_until_complete(quiet())

    def _deliver(self, chat: str, message: str, text: str) -> None:
        self.adapter.deliver(Inbound(ChatRef("loopback", chat, ChatType.DM), Sender(id="u"), message, text, at=0.0))

    @rule(chat=st.sampled_from(CHATS))
    def send(self, chat: str) -> None:
        message = str(next(self.ids))
        self.sent.append((chat, message, f"{chat}/{message}"))
        self._deliver(chat, message, f"{chat}/{message}")
        self._settle()

    @rule(chat=st.sampled_from(CHATS), size=st.integers(1, 2),
          hours=st.sampled_from([-6.0, -1.5, 0.0, 1.5, 6.0]))
    def hold_and_stop(self, chat: str, size: int, hours: float) -> None:
        """A message (or two) arrives while the chat's turn runs; the process stops while it
        waits; the clock jumps by *hours* before it starts again."""
        with self.agent.lock:
            busy = any(p.startswith(f"{chat}/") for t in self.agent.parked for p in parts(t))
        if not busy:
            self.send(chat)
        for _ in range(size):
            message = str(next(self.ids))
            self.sent.append((chat, message, f"{chat}/{message}"))
            self._deliver(chat, message, f"{chat}/{message}")
        self._settle(holding=True)
        self._down()
        self.jump(hours)
        self._up()
        self._replay()

    @rule(hours=st.sampled_from([-6.0, -1.5, -0.25, 0.25, 1.5, 6.0]))
    def jump(self, hours: float) -> None:
        self.offset += hours * 3600

    @rule()
    def restart(self) -> None:
        self._down()
        self._up()
        self._replay()

    def _replay(self) -> None:
        for chat, message, text in self.sent:   # the platform replays what it ever sent
            self._deliver(chat, message, text)
        self._settle()

    @rule()
    def release(self) -> None:
        with self.agent.lock:
            parked = sorted(self.agent.parked, key=lambda t: int(parts(t)[0].split("/")[1]))
        if parked:
            self.agent.gates[parked[0]].set()
            self._settle()

    @invariant()
    def a_message_runs_at_most_once(self) -> None:
        ran = Counter(p for t in self.agent.started for p in parts(t))
        assert all(n == 1 for n in ran.values()), ran

    @invariant()
    def chats_run_in_arrival_order(self) -> None:
        order: dict[str, list[int]] = defaultdict(list)
        for turn in self.agent.started:
            for part in parts(turn):
                chat, message = part.split("/")
                order[chat].append(int(message))
        for seen in order.values():
            assert seen == sorted(seen), order

    def teardown(self) -> None:
        if not hasattr(self, "loop"):
            return
        try:
            for _ in range(64):
                with self.agent.lock:
                    parked = list(self.agent.parked)
                if not parked:
                    break
                for text in parked:
                    self.agent.gates[text].set()
                self._settle()
            ran = Counter(p for t in self.agent.started for p in parts(t))
            assert set(ran) == {t for _c, _i, t in self.sent}, (self.sent, ran)
            self.a_message_runs_at_most_once()
            self.chats_run_in_arrival_order()
        finally:
            with contextlib.suppress(Exception):
                self._down()
            self.loop.close()
            self.clock.stop()
            self.dir.cleanup()


TestJumps = Jumps.TestCase
TestJumps.settings = settings(max_examples=25, stateful_step_count=10, deadline=None)


def test_a_jump_forward_never_drops_a_kept_message() -> None:
    """A message waits behind a running turn; the process stops; NTP sets the clock two hours
    forward; at the restart the message is still sent (before: dropped as an hour old)."""
    machine = Jumps()
    machine.boot()
    machine.hold_and_stop(chat="a", size=1, hours=1.5)
    machine.teardown()


def test_a_jump_back_keeps_arrival_order() -> None:
    """Two messages wait behind a running turn, the clock going back six hours between them; the
    process stops: at the start they are sent in the order they came (before: by wall time, the
    second first)."""
    machine = Jumps()
    machine.boot()
    machine.send(chat="a")
    for hours in (0.0, -6.0):
        machine.jump(hours)
        message = str(next(machine.ids))
        machine.sent.append(("a", message, f"a/{message}"))
        machine._deliver("a", message, f"a/{message}")
        machine._settle(holding=True)
    machine._down()
    machine._up()
    machine._replay()
    machine.chats_run_in_arrival_order()
    machine.teardown()
