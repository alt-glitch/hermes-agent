"""T5 (event seq assigned outside the per-socket ordering lock): after any mix of concurrent
emitters, socket drops (also in the middle of a burst) and resumes from the client's cursor, the
client holds every seq of every stream it follows exactly once and in order, or was handed a
`reset` covering what it missed. Never a silent hole.

The client side is the cursor rule of `packages/wire/src/client.ts` (`frame()`): a reset sets
the cursor; any other frame applies only at cursor + 1 and is dropped at or below it.

Baseline counterexample (`notes/bugclasses/desktop-tui-state.md` T5, `formal/gateway_session`
`EventSeqOld.cfg`): thread A stamps seq 1, thread B stamps seq 2 and writes it, the socket drops,
seq 1 is written to the dead socket, and the replay from cursor 2 returns nothing. The `@example`
below is that schedule: a burst on one session from two threads with the socket dropped after the
first delivered frame, then a resume.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from hermes.rpc import events as ev
from hermes.rpc.live.streams import Streams
from hermes.rpc.types import Epoch, NoticeId, SessionId

SESSIONS = (SessionId("a"), SessionId("b"), None)


@dataclass
class Client:
    cursor: dict[SessionId | None, tuple[str | None, int]] = field(default_factory=dict)
    gaps: list[tuple[SessionId | None, int, int]] = field(default_factory=list)
    applied: dict[SessionId | None, list[int]] = field(default_factory=dict)

    def receive(self, text: str) -> None:
        frame = json.loads(text)["params"]
        key, seq, epoch, kind = frame["session"], frame["seq"], frame["epoch"], frame["event"]["kind"]
        if key not in self.cursor:
            return
        held_epoch, held = self.cursor[key]
        if kind == "reset":
            self.cursor[key] = (epoch, seq)
            self.applied[key] = []
            return
        if epoch != held_epoch or seq <= held:
            return
        if seq != held + 1:
            self.gaps.append((key, held, seq))
            return
        self.cursor[key] = (epoch, seq)
        self.applied.setdefault(key, []).append(seq)


class Socket:
    def __init__(self, client: Client) -> None:
        self.client = client
        self.alive = True
        self.wire: list[tuple[SessionId | None, int]] = []
        self._lock = threading.Lock()

    def deliver(self, text: str) -> None:
        with self._lock:
            if not self.alive:
                return  # written to a dead socket: lost
            frame = json.loads(text)["params"]
            if frame["event"]["kind"] != "reset":
                self.wire.append((frame["session"], frame["seq"]))
            self.client.receive(text)

    def drop(self) -> None:
        with self._lock:
            self.alive = False


class EventOrder(RuleBasedStateMachine):
    @initialize(capacity=st.integers(2, 12))
    def start(self, capacity: int) -> None:
        self.streams = Streams(Epoch("e1"), capacity=capacity)
        self.client = Client()
        self.socket = Socket(self.client)
        self.followed: set[SessionId | None] = set()

    @rule(key=st.sampled_from(SESSIONS))
    def follow(self, key: SessionId | None) -> None:
        if key in self.followed:
            return
        self.client.cursor[key] = (None, 0)
        self.followed.add(key)
        self.streams.follow(key, self.socket, None, None)

    @rule(keys=st.lists(st.sampled_from(SESSIONS), min_size=1, max_size=4), each=st.integers(1, 6),
          drop_after=st.none() | st.integers(0, 10))
    def burst(self, keys: list[SessionId | None], each: int, drop_after: int | None) -> None:
        """Threads emit concurrently; optionally the socket dies after `drop_after` frames reach it."""
        socket, delivered, barrier = self.socket, [0], threading.Barrier(len(keys))
        if drop_after is not None:
            original = socket.deliver

            def counting(text: str) -> None:
                original(text)
                delivered[0] += 1
                if delivered[0] > drop_after:
                    socket.drop()

            socket.deliver = counting  # type: ignore[method-assign]

        def emit(key: SessionId | None) -> None:
            barrier.wait()
            for index in range(each):
                self.streams.emit(key, ev.Notice(id=NoticeId(f"{key}:{index}"), level="info", text=f"{key}:{index}"))

        threads = [threading.Thread(target=emit, args=(key,)) for key in keys]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    @rule()
    def drop(self) -> None:
        self.socket.drop()

    @rule()
    def resume(self) -> None:
        """Reconnect: a new socket, then follow every stream again from the client's cursor."""
        if self.socket.alive:
            return
        self.streams.forget(self.socket)
        self.socket = Socket(self.client)
        for key in sorted(self.followed, key=str):
            epoch, seq = self.client.cursor[key]
            self.streams.follow(key, self.socket, Epoch(epoch) if epoch else None, seq if epoch else None)

    @invariant()
    def never_a_hole(self) -> None:
        assert not self.client.gaps, self.client.gaps

    @invariant()
    def wire_is_in_seq_order(self) -> None:
        for key in self.followed:
            seqs = [seq for k, seq in self.socket.wire if k == key]
            assert seqs == sorted(set(seqs)), (key, seqs)

    @invariant()
    def a_live_client_holds_every_seq(self) -> None:
        if not self.socket.alive:
            return
        for key in self.followed:
            epoch, cursor = self.client.cursor[key]
            assert epoch == "e1" and cursor == self.streams.stream(key).seq, (key, cursor)
            applied = self.client.applied.get(key, [])
            assert applied == list(range(cursor - len(applied) + 1, cursor + 1)), applied


EventOrder.TestCase.settings = settings(max_examples=150, stateful_step_count=25, deadline=None)
TestEventOrder = EventOrder.TestCase


def test_the_baseline_schedule() -> None:
    """The EventSeqOld schedule, fixed: a frame stamped while the socket died is replayed."""
    machine = EventOrder()
    machine.start(capacity=8)
    machine.follow(SessionId("a"))
    machine.burst([SessionId("a"), SessionId("a")], each=1, drop_after=0)
    machine.resume()
    machine.never_a_hole()
    machine.wire_is_in_seq_order()
    machine.a_live_client_holds_every_seq()
    assert machine.client.cursor[SessionId("a")] == ("e1", 2)
