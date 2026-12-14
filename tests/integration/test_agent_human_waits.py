"""The time a turn's question is open counts as time parked on a person (harness 67, `main`'s human_wait_window
around its approval prompt and gateway poll, #79719), however the question closes, and a delegated child's question
counts for the conversation it works for. The asker is the one a session builds (`hermes.agent.questions.Asking`);
the moments come from a clock the host moves, so nothing sleeps.
"""

import itertools
from dataclasses import replace

from hermes.agent.questions import Asking, OpenQuestion
from hermes.model import Cancel, ToolCall
from hermes.tools.questions.types import Approval, ApprovalReply, Clarify, ClarifyQuestion, NoReply, Outcome, Secret
from hermes.tools.questions.waits import HumanWaits

CALL = ToolCall("call_1", "terminal", '{"command": "rm -rf build"}')


def _asking(host: object, now: list[float], ceiling: float = 360.0) -> Asking:
    return Asking(host=host, cancel=Cancel(), emit=lambda _event: None, ids=itertools.count(1), session_id="s1",
                  waits=HumanWaits(ceiling, clock=lambda: now[0]))


def test_the_time_until_the_person_answers_counts() -> None:
    now = [100.0]

    def host(question: OpenQuestion) -> None:
        now[0] += 42.5                              # the person reads the card and decides
        question.answer(ApprovalReply("once"))

    asking = _asking(host, now)
    reply = asking.for_call(CALL)(Approval("Run it?", "rm -rf build", timeout=300))
    now[0] += 7                                     # the tool runs on: not a wait
    assert reply == ApprovalReply("once")
    assert asking.waits.seconds() == 42.5


def test_a_question_stopped_or_never_shown_counts_until_it_closed() -> None:
    now = [0.0]
    asking: Asking

    def stopped(question: OpenQuestion) -> None:
        now[0] += 10
        asking.cancel.set()

    asking = _asking(stopped, now)
    reply = asking.for_call(CALL)(Clarify((ClarifyQuestion("q0", "Which branch?"),)))
    assert isinstance(reply, NoReply) and reply.outcome is Outcome.CANCELLED
    assert asking.waits.seconds() == 10

    def unreachable(question: OpenQuestion) -> None:
        now[0] += 3
        raise ConnectionError("the client went away")

    asking = replace(asking, host=unreachable, cancel=Cancel())
    reply = asking.for_call(CALL)(Secret("GITHUB_TOKEN", "a token to push"))
    assert isinstance(reply, NoReply) and reply.outcome is Outcome.UNDELIVERED
    assert asking.waits.seconds() == 13


def test_a_wedged_host_counts_at_most_the_ceiling() -> None:
    """`main` 10fb01e725: a wait that outstays approvals.timeout + 60 s was a wedged client, not a person."""
    now = [0.0]

    def wedged(question: OpenQuestion) -> None:
        now[0] += 7200
        question.answer(ApprovalReply("deny"))

    asking = _asking(wedged, now, ceiling=65.0)
    asking.for_call(CALL)(Approval("Run it?", "make", timeout=5))
    assert asking.waits.seconds() == 65.0


def test_a_childs_question_counts_for_the_conversation_it_works_for() -> None:
    """A delegated child asks through the parent's turn's asker with its own stop signal (Session's `_channel`); the
    parent's waits grow, so a deadline over the parent's round leaves the child's approval out."""
    now = [0.0]

    def host(question: OpenQuestion) -> None:
        now[0] += 30
        question.answer(ApprovalReply("once"))

    parent = _asking(host, now)
    child = replace(parent, cancel=Cancel())
    child.for_call(ToolCall("child_call", "terminal", '{"command": "git push"}'))(Approval("Push?", "git push"))
    assert parent.waits.seconds() == 30


def test_each_wait_counts_up_to_its_own_questions_limit() -> None:
    """An approval counts up to its timeout + 60 s; a clarify with a longer limit counts up to that (main 61645cde82:
    a clarify may wait an hour, and a deadline must not cut it); a clarify with no limit is not capped; a secret has
    no timeout of its own and gets the conversation's ceiling (approvals.timeout + 60 s)."""
    now = [0.0]

    def slow(question: OpenQuestion) -> None:
        now[0] += 5000
        question.answer(NoReply(Outcome.TIMED_OUT))

    asking = _asking(slow, now, ceiling=360.0)
    ask = asking.for_call(CALL)
    ask(Approval("Run it?", "make", timeout=100.0))
    assert asking.waits.seconds() == 160.0
    ask(Clarify((ClarifyQuestion("q0", "Which branch?"),), timeout=3600.0))
    assert asking.waits.seconds() == 160.0 + 3660.0
    ask(Clarify((ClarifyQuestion("q0", "Which branch?"),)))
    assert asking.waits.seconds() == 160.0 + 3660.0 + 5000.0
    ask(Secret("GITHUB_TOKEN", "a token to push"))
    assert asking.waits.seconds() == 160.0 + 3660.0 + 5000.0 + 360.0


def test_overlapping_waits_count_up_to_the_largest_limit_among_them() -> None:
    now = [0.0]
    waits = HumanWaits(360.0, clock=lambda: now[0])
    with waits.waiting(waits.limit(Approval("Run it?", "make", timeout=10.0))):
        with waits.waiting(waits.limit(Clarify((ClarifyQuestion("q0", "Which?"),), timeout=1000.0))):
            now[0] += 900
        now[0] += 900
    assert waits.seconds() == 1060.0
