"""The one completion of a background process: a cell set at most once, by whichever observer
(output reader, poll, wait, kill, environment close) sees the end first. Later observers read
the outcome that won; they never write it (TS14)."""
from __future__ import annotations

import enum
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from hermes.tools.exec._processes import Processes
    from hermes.tools.types import ConversationState

PROCESSES_KEY = "exec.processes"     # where the conversation's `Processes` lives in `ConversationState.extra`


class Reason(enum.Enum):
    EXITED = "exited"      # the process ended on its own
    KILLED = "killed"      # process_manage kill, or the conversation closed while it ran
    LOST = "lost"          # its environment went away and the exit status cannot be known


@dataclass(frozen=True, slots=True)
class Outcome:
    exit_code: int
    reason: Reason
    source: str | None = None          # what ended it: "process.kill", "agent_close", ...
    at: float = field(default_factory=time.time)


class Completion:
    """Set once; `wait` blocks until set; subscribers run once, outside the lock, with the outcome."""

    __slots__ = ("_done", "_lock", "_outcome", "_subscribers")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._outcome: Outcome | None = None
        self._subscribers: list[Callable[[Outcome], None]] = []

    def set_once(self, outcome: Outcome) -> bool:
        """Publish *outcome* if nothing was published yet. True for the one call that published."""
        with self._lock:
            if self._outcome is not None:
                return False
            self._outcome = outcome
            subscribers, self._subscribers = self._subscribers, []
        self._done.set()
        for notify in subscribers:
            notify(outcome)
        return True

    def get(self) -> Outcome | None:
        return self._outcome

    def wait(self, timeout: float | None) -> Outcome | None:
        self._done.wait(timeout)
        return self._outcome

    def subscribe(self, notify: Callable[[Outcome], None]) -> None:
        """Call *notify* once with the outcome: now if it is already published."""
        with self._lock:
            if self._outcome is None:
                self._subscribers.append(notify)
                return
            outcome = self._outcome
        notify(outcome)


type ProcessEventKind = Literal["completion", "watch_match", "watch_disabled", "heartbeat"]


@dataclass(frozen=True, slots=True)
class Notice:
    """A message for the agent about a background process. `text` is the body the model reads, in
    `main`'s wording, which the agent renders in its notice envelope (`hermes.agent.notices`); `title`
    is the one line a surface shows."""

    kind: ProcessEventKind
    session_id: str
    text: str
    title: str
    payload: Mapping[str, Any] = field(default_factory=dict)


# --- what the agent delivers (no import of the process machinery: a conversation that never started
# a background process has nothing to deliver) --------------------------------------------------------


def _processes(state: ConversationState) -> Processes | None:
    return state.extra.get(PROCESSES_KEY)


def completions(state: ConversationState) -> list[Notice]:
    """Take every notice waiting for this conversation (completions not already consumed by a wait,
    log, kill or acknowledged poll; watch matches; heartbeats), oldest first."""
    procs = _processes(state)
    return procs.drain() if procs is not None else []


def next_completion(state: ConversationState, timeout: float | None) -> Notice | None:
    """Block until the next notice arrives (None after *timeout* seconds, or at once when the
    conversation has no background process)."""
    procs = _processes(state)
    return procs.next(timeout) if procs is not None else None


def expecting(state: ConversationState) -> bool:
    """A running process will still announce something (notify, watch patterns or heartbeats)."""
    procs = _processes(state)
    return procs is not None and procs.expecting()
