"""Time spent parked on a person's answer (`main`'s approval/human_wait.py, #79719).

The session's asker (`hermes.agent.questions.Asking`) counts every question its turn, or a child working for that
turn, puts to the person; code mode counts its program's own. A limit on the agent's own running time reads it at its
start and leaves the difference out at its end.
"""

import contextlib
import math
import threading
import time
from collections.abc import Callable, Generator
from typing import TYPE_CHECKING

from hermes.tools.approval.policy import read_timeout
from hermes.tools.questions.types import Approval, Clarify, Question

if TYPE_CHECKING:
    from hermes.core.config.store import Config

# Added to `approvals.timeout` for the most one wait may count (`main`'s HUMAN_WAIT_MARGIN_S).
HUMAN_WAIT_MARGIN_S = 60.0


class HumanWaits:
    """Seconds one conversation has spent parked on a person's answer.

    Every question a turn (or a child working for it) puts to the person is one wait. Waits that overlap count their
    wall clock once. A wait counts for at most its question's own limit + 60 s (`limit`): every real prompt gives
    up at its timeout, so a wait past that is a wedged host or client, and it must not keep pushing a deadline out
    (`main` 3305cfd2bb, 10fb01e725). An approval's limit is `approvals.timeout` (`main`'s one ceiling); a question
    with no timeout of its own (a secret) gets the same; a clarify with no limit is not capped (`main` exempts
    clarify from tool deadlines, 61645cde82). A deadline keeps its own start: `seconds()` then, and the difference
    later, is the waiting inside it."""

    def __init__(self, ceiling: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.ceiling = ceiling
        self._clock = clock
        self._lock = threading.Lock()
        self._open = 0
        self._since: float | None = None
        self._cap = ceiling                # the largest limit among the waits open now
        self._done = 0.0

    @classmethod
    def for_config(cls, config: Config, clock: Callable[[], float] = time.monotonic) -> HumanWaits:
        return cls(read_timeout(config) + HUMAN_WAIT_MARGIN_S, clock)

    def limit(self, question: Question) -> float:
        """The most *question*'s wait may count: its own timeout + 60 s, `ceiling` when it has none, no cap for a
        clarify without a limit."""
        match question:
            case Approval(timeout=int() | float() as timeout) | Clarify(timeout=int() | float() as timeout):
                return timeout + HUMAN_WAIT_MARGIN_S
            case Clarify(timeout=None):
                return math.inf
            case _:
                return self.ceiling

    @contextlib.contextmanager
    def waiting(self, limit: float | None = None) -> Generator[None]:
        """Count the enclosed block as parked on a person, for at most *limit* seconds (None: `ceiling`). Wrap only
        the wait for an answer."""
        with self._lock:
            cap = self.ceiling if limit is None else limit
            if self._open == 0:
                self._since, self._cap = self._clock(), cap
            else:
                self._cap = max(self._cap, cap)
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
        return min(max(0.0, now - since), self._cap)
