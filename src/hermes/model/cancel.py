"""`Cancel`: the stop signal of one unit of work (a turn), set from any thread.

Whatever blocks on the work's behalf (a model stream, a child process, a backoff sleep) registers
how to stop itself with `on_cancel`; `set` runs those hooks once, so a stop reaches a blocked
read at once instead of at its next timeout.
"""

import enum
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass

from hermes.core.units import Seconds


class StopIssuer(enum.StrEnum):
    """What stopped the work when a person did not: the slug in `main`'s `interrupted_by_system(<issuer>)` exit
    reason (6a99766424, #112647: a watchdog's or a shutdown's stop read as a person pressing Stop, and the
    investigation went to the wrong place)."""

    SHUTDOWN = "gateway_shutdown"            # the server running the turn is closing
    CRON = "cron_run_stopped"                # the scheduler stopped the run
    RUNTIME_LIMIT = "runtime_limit"          # a kanban worker's time ran out
    CLAIM_ENDED = "kanban_claim_ended"
    CLAIM_LOST = "kanban_claim_lost"
    LEASE_CHECK = "kanban_lease_check_failed"
    PROFILE = "profile_changed"              # the profile the turn runs in changed under it
    SESSION_CLOSED = "session_closed"        # the conversation (a delegated child's parent) closed
    STALE = "stale"                          # a delegated child stopped making progress
    TIMED_OUT = "timed_out"
    REVIEW = "review_cancelled"              # a background review gave way to the live conversation


@dataclass(frozen=True, slots=True)
class Stop:
    """Why the work stopped: `reason` in words, and `issuer`, None when a person stopped it (Stop, Esc, /stop, a
    message sent to cut in), else what did."""

    reason: str = "interrupted"
    issuer: StopIssuer | None = None

    @classmethod
    def by(cls, issuer: StopIssuer, reason: str = "") -> Stop:
        return cls(reason or issuer.value.replace("_", " "), issuer)

    def exit_reason(self, *, during_call: bool = False) -> str:
        """`main`'s `turn_exit_reason` for a turn this stopped (agent/interrupt_control.py)."""
        if during_call:
            return f"interrupted_during_api_call({self.issuer})" if self.issuer else "interrupted_during_api_call"
        return f"interrupted_by_system({self.issuer})" if self.issuer else "interrupted_by_user"


class Cancelled(Exception):
    """The work stopped because its `Cancel` was set."""


class Cancel:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._hooks: dict[int, Callable[[], None]] = {}
        self._next = 0
        self.stop: Stop | None = None

    @property
    def is_set(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self.stop.reason if self.stop is not None else ""

    def set(self, stop: Stop = Stop()) -> bool:
        """Stop the work; True for the call that stopped it, False when it was already stopped (the first stop's
        cause stays: a shutdown never relabels a person's Stop, main 027f587ea4)."""
        with self._lock:
            if self._event.is_set():
                return False
            self.stop = stop
            self._event.set()
            hooks = list(self._hooks.values())
        for hook in hooks:
            hook()
        return True

    def wait(self, timeout: Seconds) -> bool:
        """Sleep up to *timeout* seconds; True (early) when the work was stopped."""
        return self._event.wait(timeout)

    def check(self) -> None:
        if self._event.is_set():
            raise Cancelled(self.reason)

    @contextmanager
    def on_cancel(self, hook: Callable[[], None]) -> Generator[None]:
        """Run *hook* if the work is stopped while the block runs (at once if it already is)."""
        with self._lock:
            key, self._next = self._next, self._next + 1
            self._hooks[key] = hook
            already = self._event.is_set()
        if already:
            hook()
        try:
            yield
        finally:
            with self._lock:
                self._hooks.pop(key, None)
