"""Questions to the user from inside a turn: one open question, one host callable, one close.

A tool calls `ToolContext.ask(question)`. The session gives the question an id, publishes
`QuestionOpened`, and hands an `OpenQuestion` to the host's `Ask` callable. The host answers it
then and there (a blocking prompt) or later from any thread (an RPC `turn.respond`). The tool
waits until the first of: an answer, an interrupt of the turn (`cancelled`), the host's callable
raising (`undelivered`). Then `QuestionClosed` is published, once, and the tool gets its reply.
Every answer after the first, and any answer after the close, is refused.

While a question is open the conversation is parked on a person: `HumanWaits` records that time (`main`'s
approval/human_wait.py, #79719), so a limit on the agent's own running time can leave it out.
"""

import itertools
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.model import Cancel, ToolCall
from hermes.tools.questions.types import Approval, ApprovalReply, Decision, NoReply, Outcome, Question, Reply
from hermes.tools.questions.waits import HumanWaits

if TYPE_CHECKING:
    from hermes.agent.plugin_hooks import Fired

logger = logging.getLogger(__name__)


class OpenQuestion:
    """A question waiting for the user. Hosts call `answer`; everything else is read-only."""

    def __init__(self, question_id: str, question: Question, call: ToolCall | None) -> None:
        self.id = question_id
        self.question = question
        self.call = call
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._reply: Reply | None = None

    def answer(self, reply: Reply) -> bool:
        """Settle the question with *reply*; True for the one call that settled it."""
        with self._lock:
            if self._reply is not None:
                return False
            self._reply = reply
        self._done.set()
        return True

    @property
    def closed(self) -> bool:
        return self._done.is_set()

    def _wait(self) -> Reply:
        self._done.wait()
        assert self._reply is not None
        return self._reply


Ask = Callable[[OpenQuestion], None]


@dataclass(frozen=True, slots=True)
class QuestionOpened:
    question: OpenQuestion


@dataclass(frozen=True, slots=True)
class QuestionClosed:
    id: str
    outcome: Outcome
    decision: Decision | None = None   # an approval's answer, when the user gave one


def outcome_of(reply: Reply) -> Outcome:
    return reply.outcome if isinstance(reply, NoReply) else Outcome.ANSWERED


@dataclass(frozen=True, slots=True)
class Asking:
    """The asker one turn hands its tools: bound to the session's host callable, the turn's stop
    signal and its event sink."""

    host: Ask
    cancel: Cancel
    emit: Callable[[QuestionOpened | QuestionClosed], None]
    ids: itertools.count[int]
    session_id: str
    waits: HumanWaits                  # the conversation's; a child working for this turn adds to it
    hooks: Fired | None = None         # plugin `approval.*` hooks; None when no plugin wants them

    def for_call(self, call: ToolCall) -> CallAsker:
        return CallAsker(self, call)

    def ask(self, question: Question, call: ToolCall | None) -> Reply:
        pending = OpenQuestion(f"{self.session_id}:q{next(self.ids)}", question, call)
        approval = self.hooks if isinstance(question, Approval) else None
        if approval is not None and isinstance(question, Approval):
            approval.approval_asked(pending.id, question.detail, question.title)
        self.emit(QuestionOpened(pending))

        def cancelled() -> None:
            pending.answer(NoReply(Outcome.CANCELLED, f"the turn was stopped ({self.cancel.reason or 'interrupted'})"))

        with self.cancel.on_cancel(cancelled), self.waits.waiting():
            try:
                if not pending.closed:
                    self.host(pending)
            except Exception as error:
                logger.warning("the host could not ask %s: %s", pending.id, error)
                pending.answer(NoReply(Outcome.UNDELIVERED, f"the question could not be shown: {error}"))
            reply = pending._wait()
        self.emit(QuestionClosed(pending.id, outcome_of(reply),
                                 reply.decision if isinstance(reply, ApprovalReply) else None))
        if approval is not None:
            approval.approval_answered(pending.id, _choice(reply))
        return reply


@dataclass(frozen=True, slots=True)
class CallAsker:
    """What one tool call's `ToolContext.ask` is: the turn's asker, naming the call. A delegated child working for
    this call asks through the same asker (`asking`), so its questions reach the person this conversation's turn
    reaches."""

    asking: Asking
    call: ToolCall

    def __call__(self, question: Question) -> Reply:
        return self.asking.ask(question, self.call)


def _choice(reply: Reply) -> str:
    """What `approval.response` says was chosen: the decision, `timeout`, or `deny` for a question
    nobody answered (the command does not run)."""
    if isinstance(reply, ApprovalReply):
        return reply.decision
    return "timeout" if isinstance(reply, NoReply) and reply.outcome is Outcome.TIMED_OUT else "deny"
