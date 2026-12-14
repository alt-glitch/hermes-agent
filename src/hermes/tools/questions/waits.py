"""Time spent parked on a person's answer (`main`'s approval/human_wait.py, #79719).

The session's asker (`hermes.agent.questions.Asking`) counts every question its turn, or a child working for that
turn, puts to the person; code mode counts its program's own. A limit on the agent's own running time reads it at its
start and leaves the difference out at its end.
"""

import contextlib
import threading
import time
from collections.abc import Callable, Generator
from typing import TYPE_CHECKING

from hermes.tools.approval.policy import read_timeout

if TYPE_CHECKING:
    from hermes.core.config.store import Config

# Added to `approvals.timeout` for the most one wait may count (`main`'s HUMAN_WAIT_MARGIN_S).
HUMAN_WAIT_MARGIN_S = 60.0


class HumanWaits:
    """Seconds one conversation has spent parked on a person's answer.

    Every question a turn (or a child working for it) puts to the person is one wait. Waits that overlap count their
    wall clock once. One wait counts for at most `ceiling` seconds (`approvals.timeout` + 60): every real prompt
    gives up at its own timeout, so a wait past that is a wedged host or client, and it must not keep pushing a
    deadline out (`main` 3305cfd2bb, 10fb01e725). A deadline keeps its own start: `seconds()` then, and the
    difference later, is the waiting inside it."""

    def __init__(self, ceiling: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.ceiling = ceiling
        self._clock = clock
        self._lock = threading.Lock()
        self._open = 0
        self._since: float | None = None
        self._done = 0.0

    @classmethod
    def for_config(cls, config: Config, clock: Callable[[], float] = time.monotonic) -> HumanWaits:
        return cls(read_timeout(config) + HUMAN_WAIT_MARGIN_S, clock)

    @contextlib.contextmanager
    def waiting(self) -> Generator[None]:
        """Count the enclosed block as parked on a person. Wrap only the wait for an answer."""
        with self._lock:
            if self._open == 0:
                self._since = self._clock()
            self._open += 1
        try:
            yield
        finally:
            with self._lock:
                self._open -= 1
                if self._open == 0 and self._since is not None:
                    self._done += self._counted(self._since, self._clock())
                    self._since = None

    def seconds(self) -> float:
        """Every finished wait plus the one open now; never goes down."""
        with self._lock:
            now = self._clock()
            return self._done + (self._counted(self._since, now) if self._since is not None else 0.0)

    def _counted(self, since: float, now: float) -> float:
        return min(max(0.0, now - since), self.ceiling)
