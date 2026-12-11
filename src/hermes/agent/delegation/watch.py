"""A running child's liveness: its progress signals (`Activity`) and the wait that ends when it
finishes, goes quiet past `delegation.child_timeout_seconds`, or freezes past the stale thresholds
(`watch`), with `main`'s one budget warning at 80% of a quiet window.

The window bounds inactivity, not run time: every completed request, tool change or activity tick
starts it again. Work in flight ticks as `main`'s heartbeats tick it: a model request waiting for
its first chunk and a tool every 30 s, a terminal command every 10 s (so a 75 s command under a
30 s window is never warned, as `main` was observed doing). Time comes from a `Clock`, so a test
can run a 30 s window in a fraction of that.
"""
from __future__ import annotations

import enum
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from hermes.agent.events import Event, MessageStarted, Retrying, ToolFinished, ToolStarted, TurnEnded, UsageReported
from hermes.model import ReasoningDelta, TextDelta

WARNING_FRACTION = 0.8
POLL = 5.0                             # how often a configured window re-reads the signals
HEARTBEAT = 30.0                       # main's heartbeat: the stale verdict's cycle
STALE_IDLE = 15 * HEARTBEAT            # frozen between steps: 450 s
STALE_IN_TOOL = 40 * HEARTBEAT         # frozen inside one tool: 1200 s
STALE_GRACE = 2.0                      # after a stale verdict, how long a real result may still land
_TICK = {"terminal": 10.0}             # a tool's heartbeat when it is not HEARTBEAT


class Clock(Protocol):
    def now(self) -> float: ...

    def wait(self, event: threading.Event, seconds: float) -> bool: ...


@dataclass(frozen=True, slots=True)
class Monotonic:
    def now(self) -> float:
        return time.monotonic()

    def wait(self, event: threading.Event, seconds: float) -> bool:
        return event.wait(max(0.0, seconds))


class Activity:
    """The child's progress signals, fed its events in order (from its turn's thread) and read from
    the waiting thread: `(requests started, the tool running, the activity clock)`."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self.calls = 0
        self._tools: dict[str, str] = {}
        self._waiting = False          # a request sent, its first chunk not yet back
        self._last = clock.now()

    def observe(self, event: Event) -> None:
        with self._lock:
            self._last = self.clock.now()
            match event:
                case MessageStarted():
                    self.calls += 1
                    self._waiting = True
                case Retrying():       # the backoff before the same request goes again
                    self._waiting = True
                case ToolStarted(call):
                    self._waiting = False
                    self._tools[call.id] = call.name
                case ToolFinished(call):
                    self._tools.pop(call.id, None)
                case TextDelta() | ReasoningDelta() | UsageReported():
                    self._waiting = False
                case TurnEnded():
                    self._waiting = False
                    self._tools.clear()

    def fingerprint(self, now: float) -> tuple[int, str | None, float]:
        with self._lock:
            tool = next(reversed(self._tools.values()), None)
            return self.calls, tool, self._ticked(now)

    def tool(self) -> str | None:
        with self._lock:
            return next(reversed(self._tools.values()), None)

    def age(self, now: float) -> float:
        """Seconds since the activity clock last ticked (`last_event_age`)."""
        with self._lock:
            return round(max(0.0, now - self._ticked(now)), 2)

    def _ticked(self, now: float) -> float:
        if self._tools:
            beat = min(_TICK.get(name, HEARTBEAT) for name in self._tools.values())
        elif self._waiting:
            beat = HEARTBEAT
        else:
            return self._last
        return self._last + math.floor(max(0.0, now - self._last) / beat) * beat


class Verdict(enum.Enum):
    FINISHED = "finished"              # the run ended on its own
    EXPIRED = "expired"                # the configured window passed with no progress
    STALE = "stale"                    # frozen past the heartbeat's stale threshold


@dataclass(frozen=True, slots=True)
class Ending:
    verdict: Verdict
    after: float | None = None         # the window or stale threshold that ended the wait


def window_of(raw: Any) -> float | None:
    """`delegation.child_timeout_seconds`: None (0, negative, unset or not a number: no cap), else
    at least 30 s."""
    try:
        value = float(raw) if raw is not None else 0.0
    except (TypeError, ValueError):
        return None
    return None if not math.isfinite(value) or value <= 0 else max(30.0, value)


def watch(done: threading.Event, activity: Activity, window: float | None, clock: Clock,
          warn: Callable[[float, float], object]) -> Ending:
    """Wait for *done*. A quiet stretch of *window* seconds (None: no cap) ends it EXPIRED, after
    one `warn(idle, window)` at 80% of that stretch; a fresh stretch gets its own warning. A
    fingerprint frozen past the stale threshold ends it STALE whether or not a window is set."""
    fingerprint = activity.fingerprint(clock.now())
    changed = clock.now()
    warned = False
    while True:
        now = clock.now()
        stale = STALE_IN_TOOL if fingerprint[1] else STALE_IDLE
        if window is not None and now - changed >= window:
            return Ending(Verdict.EXPIRED, window)
        if now - changed >= stale:
            return Ending(Verdict.STALE, stale)
        step = min(POLL if window is not None else HEARTBEAT, changed + stale - now)
        if window is not None:
            step = min(step, changed + window - now)
            if not warned:
                step = min(step, max(changed + window * WARNING_FRACTION - now, 0.0))
        if clock.wait(done, step) or done.is_set():
            return Ending(Verdict.FINISHED)
        now = clock.now()
        current = activity.fingerprint(now)
        if current != fingerprint:
            fingerprint, changed, warned = current, now, False
        elif window is not None and not warned and now - changed >= window * WARNING_FRACTION:
            warned = True
            warn(now - changed, window)
