"""The one boundary every call into plugin code goes through (bug class TS16).

`main` had a wrapper per callback kind, each with its own exception set and timeout, and fixed the gaps
one at a time (`656c1c9bda` SystemExit in three more kinds, `9863e315f1` a load deadline, `cdd58810a4` one
worker per stuck callback, `3f80dc9a5a` report once). Here there is one: `call(fn, ...)` catches every
exception a plugin can raise, `SystemExit` included (only the user's Ctrl-C passes through), and with a
deadline runs the call on a daemon worker that is abandoned when it overruns. A plugin that has left
`MAX_STUCK` workers running is not called again in this process: its calls answer at once with the reason.
"""

from __future__ import annotations

import contextvars
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

MAX_STUCK = 3


@dataclass(frozen=True, slots=True)
class Failed:
    """A call that did not return: `reason` is what a person reads (`ValueError: bad host`, `timed out after
    10 s`, `SystemExit(0) raised`)."""

    reason: str
    timed_out: bool = False
    error: BaseException | None = field(default=None, compare=False, repr=False)


@dataclass(slots=True)
class Stuck:
    """Workers one plugin left running, shared by every call into that plugin."""

    running: list[threading.Thread] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def count(self) -> int:
        with self.lock:
            self.running = [t for t in self.running if t.is_alive()]
            return len(self.running)

    def add(self, worker: threading.Thread) -> None:
        with self.lock:
            self.running.append(worker)


def describe(error: BaseException) -> str:
    if isinstance(error, SystemExit):
        return f"SystemExit({error.code!r}) raised"
    text = str(error).strip()
    return f"{type(error).__name__}: {text}" if text else type(error).__name__


def call(fn: Callable[..., Any], *args: Any, deadline: float | None = None, stuck: Stuck | None = None,
         name: str = "plugin") -> Any:
    """`fn(*args)`, or `Failed` when it raised or overran *deadline* seconds. Never raises, except
    KeyboardInterrupt from an inline call (the user stopping Hermes)."""
    if stuck is not None and stuck.count() >= MAX_STUCK:
        return Failed(f"{MAX_STUCK} earlier calls into it never returned; restart Hermes to use it again")
    if deadline is None or deadline <= 0:
        try:
            return fn(*args)
        except KeyboardInterrupt:
            raise
        except BaseException as error:
            return Failed(describe(error), error=error)
    return _with_deadline(fn, args, deadline, stuck, name)


def _with_deadline(fn: Callable[..., Any], args: tuple[Any, ...], deadline: float, stuck: Stuck | None,
                   name: str) -> Any:
    box: list[Any] = []
    context = contextvars.copy_context()

    def run() -> None:
        try:
            box.append(("ok", context.run(fn, *args)))
        except BaseException as error:
            box.append(("error", error))

    worker = threading.Thread(target=run, name=f"hermes-plugin:{name}", daemon=True)
    started = time.monotonic()
    worker.start()
    worker.join(deadline)
    if worker.is_alive():
        if stuck is not None:
            stuck.add(worker)
        return Failed(f"timed out after {time.monotonic() - started:.0f} s", timed_out=True)
    kind, value = box[0]
    return value if kind == "ok" else Failed(describe(value), error=value)
