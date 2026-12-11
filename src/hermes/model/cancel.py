"""`Cancel`: the stop signal of one unit of work (a turn), set from any thread.

Whatever blocks on the work's behalf (a model stream, a child process, a backoff sleep) registers
how to stop itself with `on_cancel`; `set` runs those hooks once, so a stop reaches a blocked
read at once instead of at its next timeout.
"""
from __future__ import annotations

import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager

from hermes.core.units import Seconds


class Cancelled(Exception):
    """The work stopped because its `Cancel` was set."""


class Cancel:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._hooks: dict[int, Callable[[], None]] = {}
        self._next = 0
        self.reason = ""

    @property
    def is_set(self) -> bool:
        return self._event.is_set()

    def set(self, reason: str = "interrupted") -> bool:
        """Stop the work; True for the call that stopped it, False when it was already stopped."""
        with self._lock:
            if self._event.is_set():
                return False
            self.reason = reason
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
