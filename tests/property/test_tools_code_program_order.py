"""The order a code-mode program's tool calls run in (`hermes.tools.exec.code.schedule`), with real threads.

For any mix of parallel-safe calls and barriers, any width and any order the running calls happen to end in:

- a barrier (a tool that is not `parallel_safe`) never runs beside another call;
- calls start in the order they were issued (a read issued after a write waits for the write);
- at most `width` calls run at once, and parallel-safe neighbours do run together up to that width;
- after `stop()`, nothing starts; queued calls resolve as `Stopped` without running; every call resolves once.

Each call blocks on its own event; the test releases running calls in the order Hypothesis draws, and waits on the
released call's future, which resolves only after the calls its end let start have started.
"""

import threading
from concurrent.futures import Future

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.tools.exec.code.schedule import Request, Scheduler, Stopped


class Harness:
    def __init__(self, width: int) -> None:
        self.gates: dict[int, threading.Event] = {}
        self.ran: list[int] = []
        self.started: list[int] = []
        self.running: set[int] = set()
        self.overlaps: list[tuple[int, frozenset[int]]] = []
        self.peak = 0
        self.lock = threading.Lock()
        self.scheduler: Scheduler[int] = Scheduler(self.run, width=width, started=self.start)

    def start(self, request: Request) -> None:
        with self.lock:
            self.started.append(request.index)
            self.overlaps.append((request.index, frozenset(self.running)))
            self.running.add(request.index)
            self.peak = max(self.peak, len(self.running))
            self.gates.setdefault(request.index, threading.Event())

    def release_all(self) -> None:
        """Let every call that has started (or will) end, so a failed example leaves no thread behind."""
        self.scheduler.stop()
        with self.lock:
            gates = list(self.gates.values())
        for gate in gates:
            gate.set()

    def run(self, request: Request) -> int:
        with self.lock:
            gate = self.gates[request.index]
        gate.wait()
        with self.lock:
            self.ran.append(request.index)
            self.running.discard(request.index)
        return request.index


@settings(max_examples=150, deadline=None)
@given(flags=st.lists(st.booleans(), min_size=1, max_size=10), width=st.integers(1, 4), data=st.data())
def test_barriers_run_alone_in_issue_order_within_the_width(flags: list[bool], width: int, data: st.DataObject) -> None:
    h = Harness(width)
    futures: list[Future[int | Stopped]] = [h.scheduler.submit(f"t{i}", {}, parallel) for i, parallel in
                                            enumerate(flags)]
    try:
        with h.lock:
            assert h.started == _first_wave(flags, width), "parallel-safe neighbours did not start together"
        while len(h.ran) < len(flags):
            with h.lock:
                running = sorted(h.running)
            assert running, "a call is queued but nothing runs"
            pick = data.draw(st.sampled_from(running))
            h.gates[pick].set()
            assert futures[pick].result(timeout=30) == pick
    finally:
        h.release_all()
        h.scheduler.close()
    assert h.started == list(range(len(flags)))
    for index, beside in h.overlaps:
        if not flags[index]:
            assert not beside, f"barrier {index} started beside {set(beside)}"
        assert not any(not flags[other] for other in beside), f"{index} started beside a running barrier"
    assert h.peak <= width


def _first_wave(flags: list[bool], width: int) -> list[int]:
    """What may start before anything ends: a leading barrier alone, or the leading parallel-safe calls up to width."""
    if not flags[0]:
        return [0]
    wave: list[int] = []
    for i, parallel in enumerate(flags):
        if not parallel or len(wave) == width:
            break
        wave.append(i)
    return wave


@settings(max_examples=150, deadline=None)
@given(flags=st.lists(st.booleans(), min_size=1, max_size=10), width=st.integers(1, 4),
       finished=st.integers(0, 10), late=st.integers(0, 3))
def test_after_stop_nothing_starts_and_every_call_resolves_once(flags: list[bool], width: int, finished: int,
                                                                late: int) -> None:
    h = Harness(width)
    futures = [h.scheduler.submit(f"t{i}", {}, parallel) for i, parallel in enumerate(flags)]
    for _ in range(min(finished, len(flags))):
        with h.lock:
            running = sorted(h.running)
        if not running:
            break
        h.gates[running[0]].set()
        futures[running[0]].result(timeout=30)
    with h.lock:
        started_before = list(h.started)
    h.scheduler.stop()
    futures += [h.scheduler.submit("late", {}, True) for _ in range(late)]
    h.release_all()
    h.scheduler.close()
    assert h.started == started_before, "a call started after stop()"
    outcomes = [f.result(timeout=30) for f in futures]
    for index, outcome in enumerate(outcomes):
        if index in started_before:
            assert outcome == index
        else:
            assert isinstance(outcome, Stopped) and outcome.request.index == index
    assert sorted(h.ran) == sorted(started_before)
