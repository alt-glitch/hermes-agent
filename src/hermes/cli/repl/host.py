"""One conversation as the terminal drives it: the session, the turn running on a worker thread,
the prompts typed while it runs, and the state that decides what a keystroke means.

`TurnState` is the lifecycle of the conversation's current turn and `TRANSITIONS` the only moves
it makes; every move goes through `Host._move`, so a state the table does not allow is a bug that
raises instead of a screen that lies. Events from the agent arrive on the worker thread and wait
in `inbox` until the surface drains them on its own thread, in order.
"""

import enum
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.slash.reply import SkillLine

if TYPE_CHECKING:  # the agent loads with the session, after the prompt is up
    from pathlib import Path

    from hermes.agent import Event, OpenQuestion, Session, TurnResult


class TurnState(enum.Enum):
    IDLE = "idle"          # waiting for the user
    RUNNING = "running"    # a turn streams, calls tools, or waits on the model
    ASKING = "asking"      # a tool waits for the user's answer to a question (one or more open)
    STOPPING = "stopping"  # interrupted; the turn is winding down to its TurnEnded


class Move(enum.Enum):
    SUBMIT = "submit"
    ASK = "ask"
    ANSWER = "answer"
    INTERRUPT = "interrupt"
    END = "end"


TRANSITIONS: dict[tuple[TurnState, Move], TurnState] = {
    (TurnState.IDLE, Move.SUBMIT): TurnState.RUNNING,
    (TurnState.RUNNING, Move.ASK): TurnState.ASKING,
    (TurnState.ASKING, Move.ASK): TurnState.ASKING,        # a parallel tool asks too
    (TurnState.STOPPING, Move.ASK): TurnState.STOPPING,    # asked as the stop arrived; the agent cancels it
    (TurnState.ASKING, Move.ANSWER): TurnState.RUNNING,    # the last open question closed
    (TurnState.STOPPING, Move.ANSWER): TurnState.STOPPING,
    (TurnState.RUNNING, Move.INTERRUPT): TurnState.STOPPING,
    (TurnState.ASKING, Move.INTERRUPT): TurnState.STOPPING,
    (TurnState.STOPPING, Move.INTERRUPT): TurnState.STOPPING,
    (TurnState.RUNNING, Move.END): TurnState.IDLE,
    (TurnState.ASKING, Move.END): TurnState.IDLE,
    (TurnState.STOPPING, Move.END): TurnState.IDLE,
}


class IllegalMove(RuntimeError):
    """A move the turn-state table does not allow from the current state."""


class BusyInput(enum.StrEnum):
    """`display.busy_input_mode`: what text typed while a turn runs does."""

    INTERRUPT = "interrupt"   # redirect the turn where possible, else stop and resubmit
    QUEUE = "queue"           # the text waits for the turn to end
    STEER = "steer"           # the text reaches the model after the next tool results

    @classmethod
    def parse(cls, value: object) -> BusyInput:
        try:
            return cls(str(value).strip().lower())
        except ValueError:
            return cls.INTERRUPT


class Disposition(enum.Enum):
    """What became of text typed while a turn runs."""

    STEERED = "steered"
    QUEUED = "queued"
    REDIRECTED = "redirected"     # the running turn took the text as a correction and goes on
    INTERRUPTED = "interrupted"   # the turn was stopped; the text is queued first


@dataclass(frozen=True, slots=True)
class Stats:
    """The counts the exit summary reports, from the transcript."""

    messages: int
    user: int
    tool_calls: int


class Host:
    """Drive *session* one turn at a time. Calls from the surface's thread; `inbox` fills from the
    worker's."""

    def __init__(self, session: Session, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.session = session
        self.state = TurnState.IDLE
        self.inbox: queue.SimpleQueue[Event] = queue.SimpleQueue()
        self.pending: deque[str] = deque()
        self.unsent_skill: str | None = None
        self.started = clock()
        self.last_result: TurnResult | None = None
        self.questions: dict[str, OpenQuestion] = {}   # opened by the agent and not yet closed by it
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._turn_started = 0.0
        self._clock = clock

    def _move(self, move: Move) -> TurnState:
        with self._lock:
            target = TRANSITIONS.get((self.state, move))
            if target is None:
                raise IllegalMove(f"{move.value} while {self.state.value}")
            self.state = target
            return target

    @property
    def busy(self) -> bool:
        return self.state is not TurnState.IDLE

    def submit(self, text: str, *, images: tuple[Path, ...] = (), guidance: str = "") -> None:
        """Start a turn with *text* on the worker thread. *guidance* (how to answer this message, a
        voice turn's) rides on the model's copy of the message, never in the system prompt."""
        self._move(Move.SUBMIT)
        self.unsent_skill = None
        self._turn_started = self._clock()
        self._worker = threading.Thread(target=self._run, args=(text, images, guidance),
                                        name="hermes-turn", daemon=True)
        self._worker.start()

    def _run(self, text: str, images: tuple[Path, ...], guidance: str) -> None:
        from hermes.agent import EndReason, Kind, Notice, TurnEnded, TurnResult, UserMessage

        message: str | UserMessage = text
        try:
            if isinstance(text, SkillLine):
                from hermes.core.config.store import Unreadable
                from hermes.core.profiles.ownership import RunsElsewhere
                from hermes.slash.skills import invocation

                try:
                    context = invocation(text, self.session.skill_context(), revision=text.revision, replay=text.replay)
                    message = UserMessage.typed(str(text)).with_context(context, skill_revision=text.revision)
                except (ValueError, OSError, Unreadable, RunsElsewhere) as error:
                    self.unsent_skill = str(text)
                    self.inbox.put(TurnEnded(TurnResult(EndReason.MODEL_ERROR, error=str(error))))
                    return
            self.session.run_turn(message, self.inbox.put, images=images,
                                  ahead=(Notice(Kind.GUIDANCE, guidance),) if guidance else ())
        except BaseException as error:  # the surface must still hear the turn end
            self.inbox.put(TurnEnded(TurnResult(EndReason.MODEL_ERROR, error=f"{type(error).__name__}: {error}")))
            raise

    def settle(self, event: Event) -> None:
        """Account for *event* as the surface drains it: a question the agent opens moves the turn
        to ASKING, the close of the last open one back to RUNNING, `TurnEnded` to IDLE. The agent
        closes every question it opens exactly once (`QuestionClosed`), so `questions` is the
        open set the screen must show."""
        from hermes.agent import QuestionClosed, QuestionOpened, TurnEnded

        if isinstance(event, QuestionOpened):
            self.questions[event.question.id] = event.question
            self._move(Move.ASK)
        elif isinstance(event, QuestionClosed):
            if self.questions.pop(event.id, None) is not None and not self.questions:
                self._move(Move.ANSWER)
        elif isinstance(event, TurnEnded):
            self._move(Move.END)
            self.questions.clear()
            self.last_result = event.result
            self.pending.extendleft(reversed(event.result.unsent_steers))
            if self._worker is not None:
                self._worker.join()
                self._worker = None

    def interrupt(self) -> bool:
        """Stop the running turn; False when none runs."""
        if self.state is TurnState.IDLE:
            return False
        self._move(Move.INTERRUPT)
        self.session.interrupt()
        return True

    def busy_input(self, text: str, mode: BusyInput) -> Disposition:
        """Text typed while a turn runs, as *mode* says. Interrupt mode redirects the running turn
        as `main` does (the request in flight is cut and asked again with the correction, completed
        work kept); only when the turn cannot take it is the turn stopped and the text sent next."""
        if mode is BusyInput.STEER and self.session.steer(text):
            return Disposition.STEERED
        if mode is BusyInput.INTERRUPT and self.state is TurnState.RUNNING and self.session.redirect(text):
            return Disposition.REDIRECTED
        if mode is BusyInput.INTERRUPT and self.state in (TurnState.RUNNING, TurnState.ASKING):
            if self.session.redirect(text):
                return Disposition.REDIRECTED
            self.pending.appendleft(text)
            self.interrupt()
            return Disposition.INTERRUPTED
        self.pending.append(text)
        return Disposition.QUEUED

    def wait(self, timeout: float | None = None) -> Event | None:
        try:
            return self.inbox.get(timeout=timeout)
        except queue.Empty:
            return None

    def turn_elapsed(self) -> float:
        return self._clock() - self._turn_started if self.busy else 0.0

    def stats(self) -> Stats:
        rows = self.session.transcript.messages
        user = sum(1 for row in rows if row.get("role") == "user")
        tools = sum(1 for row in rows if row.get("role") == "tool" or row.get("tool_calls"))
        return Stats(len(rows), user, tools)
