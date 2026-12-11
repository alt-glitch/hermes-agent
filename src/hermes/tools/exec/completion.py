"""The one completion of a background process: a cell set at most once, by whichever observer
(output reader, poll, wait, kill, environment close) sees the end first. Later observers read
the outcome that won; they never write it (TS14)."""

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from hermes.core.background import Finished, OutputChunk, Process, ProcId, Stdin, StopSource
from hermes.core.units import Seconds

if TYPE_CHECKING:
    from hermes.tools.exec.processes import Proc, Processes
    from hermes.tools.registry.types import ConversationState

PROCESSES_KEY = "exec.processes"     # where the conversation's `Processes` lives in `ConversationState.extra`


class Completion:
    """Set once; `wait` blocks until set; subscribers run once, outside the lock, with the finished state."""

    __slots__ = ("_done", "_lock", "_outcome", "_subscribers")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._outcome: Finished | None = None
        self._subscribers: list[Callable[[Finished], None]] = []

    def set_once(self, outcome: Finished) -> bool:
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

    def get(self) -> Finished | None:
        return self._outcome

    def wait(self, timeout: Seconds | None) -> Finished | None:
        self._done.wait(timeout)
        return self._outcome

    def subscribe(self, notify: Callable[[Finished], None]) -> None:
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
    process: Process | None = None
    """The process the notice is about, as a value: a surface renders it, the agent's serializer may word it."""


# --- what the agent delivers (no import of the process machinery: a conversation that never started
# a background process has nothing to deliver) --------------------------------------------------------


def _processes(state: ConversationState) -> Processes | None:
    return state.extra.get(PROCESSES_KEY)


def completions(state: ConversationState) -> list[Notice]:
    """Take every notice waiting for this conversation (completions not already consumed by a wait,
    log, kill or acknowledged poll; watch matches; heartbeats), oldest first."""
    procs = _processes(state)
    return procs.drain() if procs is not None else []


def next_completion(state: ConversationState, timeout: Seconds | None) -> Notice | None:
    """Block until the next notice arrives (None after *timeout* seconds, or at once when the
    conversation has no background process)."""
    procs = _processes(state)
    return procs.next(timeout) if procs is not None else None


def expecting(state: ConversationState) -> bool:
    """A running process will still announce something (notify, watch patterns or heartbeats)."""
    procs = _processes(state)
    return procs is not None and procs.expecting()


def process_values(state: ConversationState) -> tuple[Process, ...]:
    """The conversation's background processes as values, oldest first, finished ones included."""
    procs = _processes(state)
    return () if procs is None else tuple(procs.value(proc) for proc in procs.all())


def _exact(state: ConversationState, process: ProcId) -> tuple[Processes, Proc] | None:
    procs = _processes(state)
    proc = None if procs is None else procs.find(process)
    return None if procs is None or proc is None or proc.id != process else (procs, proc)


def follow_process(state: ConversationState, process: ProcId, after: int) -> OutputChunk | None:
    """What the process printed after offset *after* (a surface following it live, `processes.follow`); None when
    the conversation has no process with exactly this id."""
    found = _exact(state, process)
    return None if found is None else found[0].follow(found[1], after)


def send_to_process(state: ConversationState, process: ProcId, text: str, *, eof: bool = False) -> Stdin | None:
    """*text* to the process's stdin, then end of file when *eof* (a person typing into it, `processes.send`); None
    when the conversation has no process with exactly this id."""
    found = _exact(state, process)
    return None if found is None else found[0].send(found[1], text, eof=eof)


def stop_process(state: ConversationState, process: ProcId, stopped_by: StopSource) -> Process | None:
    """Stop one running process (a finished one is left as it is) and return its value; None when the
    conversation has no process with exactly this id."""
    procs = _processes(state)
    proc = None if procs is None else procs.find(process)
    if procs is None or proc is None or proc.id != process:
        return None
    procs.kill(proc, stopped_by)
    return procs.value(proc)
