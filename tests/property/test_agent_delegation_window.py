"""`delegation.child_timeout_seconds` bounds a child's inactivity, never its run time: every warned
child either finishes or times out, exactly once, and only a child that really went quiet is
warned or cut. Bug class: the window as a dispatch-to-death stopwatch (`main` #116001: 75 children
killed while their provider was still answering), and a warning that never comes before the cut.

Hypothesis draws a child's life on a virtual clock: model requests that wait some time for their
first chunk, tools (a terminal command or another tool) that run some time, lone chunks, and quiet
gaps between them; the child finishes after the last step, or never. The child's real event types
feed the real `Activity`; the real `watch` waits on the virtual clock (no wall time passes). The
oracle knows only `main`'s rules: progress is an event or a heartbeat (every 30 s while a request
waits or a tool runs, every 10 s while a terminal command runs); the window is re-read every 5 s.

Why a property over `watch` and not a `Session`: a real child shows a quiet stretch only when it is
frozen, which a scripted provider cannot do in bounded time; `test_agent_delegation_timeout.py`
covers one frozen child end to end.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.agent.delegation.watch import POLL, STALE_IDLE, WARNING_FRACTION, Activity, Verdict, watch
from hermes.agent.events import MessageStarted, ToolFinished, ToolStarted
from hermes.model import TextDelta, ToolCall
from hermes.tools import Status

_EPS = 1e-6
_BEAT = {"terminal": 10.0, "read_file": 30.0, "request": 30.0}


@dataclass
class Virtual:
    """A clock whose waits jump ahead, running the child's scheduled events on the way."""

    schedule: list[tuple[float, Callable[[], None]]] = field(default_factory=list)
    t: float = 0.0

    def now(self) -> float:
        return self.t

    def wait(self, event: threading.Event, seconds: float) -> bool:
        target = self.t + max(0.0, seconds)
        while self.schedule and self.schedule[0][0] <= target:
            at, act = self.schedule.pop(0)
            self.t = max(self.t, at)
            act()
            if event.is_set():
                return True
        self.t = target
        return event.is_set()


step = st.one_of(
    st.tuples(st.just("request"), st.floats(0, 100)),
    st.tuples(st.sampled_from(["terminal", "read_file"]), st.floats(0, 100)),
    st.tuples(st.just("chunk"), st.just(0.0)))
life = st.lists(st.tuples(step, st.floats(0, 100)), max_size=6)


def _live(steps: list[tuple[tuple[str, float], float]], finish_gap: float | None, clock: Virtual,
          activity: Activity, done: threading.Event) -> tuple[list[float], float | None]:
    """Schedule the child's events; return every progress instant (events and heartbeats) and when
    it finishes."""
    progress, t = [], 0.0
    for n, ((kind, length), gap) in enumerate(steps):
        call = ToolCall(f"c{n}", kind, "{}")
        if kind == "chunk":
            events = [(t, TextDelta("x"))]
        elif kind == "request":
            events = [(t, MessageStarted(f"u{n}")), (t + length, TextDelta("x"))]
        else:
            events = [(t, ToolStarted(call)), (t + length, ToolFinished(call, Status.OK, "ok"))]
        for at, event in events:
            clock.schedule.append((at, lambda e=event: activity.observe(e)))
            progress.append(at)
        if kind != "chunk":
            beat = _BEAT[kind]
            progress += [t + k * beat for k in range(1, int(length // beat) + 1) if t + k * beat < t + length]
        t += length + gap
    finish = None if finish_gap is None else t + finish_gap
    if finish is not None:
        clock.schedule.append((finish, done.set))
    clock.schedule.sort(key=lambda item: item[0])
    return sorted(progress), finish


def _last_before(progress: list[float], at: float) -> float:
    return max((p for p in progress if p <= at + _EPS), default=0.0)


@settings(max_examples=400, deadline=None)
@given(steps=life, finish_gap=st.one_of(st.none(), st.floats(0, 100)),
       window=st.one_of(st.none(), st.sampled_from([30.0, 45.0, 60.0, 120.0])))
@example(steps=[(("read_file", 40.0), 0.0)], finish_gap=1.0, window=30.0)   # a tool's heartbeat restarts the window
@example(steps=[(("terminal", 75.0), 0.0)], finish_gap=1.0, window=30.0)    # r9: never warned
@example(steps=[(("chunk", 0.0), 40.0), (("chunk", 0.0), 40.0)], finish_gap=None, window=30.0)
def test_every_warned_child_finishes_or_times_out_once(steps, finish_gap, window) -> None:
    clock = Virtual()
    activity = Activity(clock)
    done = threading.Event()
    progress, finish = _live(steps, finish_gap, clock, activity, done)
    warnings: list[tuple[float, float]] = []
    ending = watch(done, activity, window, clock, lambda idle, w: warnings.append((clock.now(), idle)))
    end = clock.now()
    marks = [0.0, *progress]
    quiet_until_end = end - _last_before(marks, end)

    if window is None:
        assert not warnings and ending.verdict is not Verdict.EXPIRED
    for at, idle in warnings:  # only a child quiet for 80% of its window is warned
        since = at - _last_before(marks, at)
        assert since >= window * WARNING_FRACTION - _EPS and idle <= since + _EPS, (at, idle, since)
    for a, b in zip(marks, [*marks[1:], end], strict=True):  # at most one warning per quiet stretch
        assert sum(a < at <= b + _EPS for at, _ in warnings) <= 1, (a, b, warnings)

    if ending.verdict is Verdict.FINISHED:
        assert finish is not None and abs(end - finish) <= _EPS
    else:
        assert finish is None or end <= finish + _EPS
    if ending.verdict is Verdict.EXPIRED:  # cut only after a whole quiet window, and warned first
        assert quiet_until_end >= window - _EPS, (quiet_until_end, window)
        assert sum(at > end - quiet_until_end + _EPS for at, _ in warnings) == 1
    if ending.verdict is Verdict.STALE:
        assert quiet_until_end >= STALE_IDLE - _EPS
    # a quiet stretch a poll longer than the window always ends the wait within it
    if window is not None:
        stops = [*marks[1:], finish if finish is not None else float("inf")]
        for a, b in zip(marks, stops, strict=True):
            if b - a >= window + POLL + _EPS:
                assert ending.verdict is not Verdict.FINISHED and end <= a + window + POLL + _EPS, (a, b, end)
                break
