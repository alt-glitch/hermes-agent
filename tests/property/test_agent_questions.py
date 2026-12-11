"""Questions to the user from inside a turn: each question opens once and closes once, before its
tool call finishes; the first answer wins and every later one is refused; an interrupt cancels a
question nobody answers; the tool's result says how the question closed.

The same class as AC8 (a turn exit that strands a call) and AC14 (a completion delivered twice),
on the user-facing channel: a question answered twice, or a turn left waiting on a question after
an interrupt. Drives a real `Session` (real home, `state.db`, the `clarify` tool, real HTTP to the
scripted provider) through generated turns whose rounds ask, with a host that answers in a
generated way: inside the call, later from another thread, twice, by raising, or never (then
the turn is interrupted, and the host answers after the close).
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.agent import (
    ClarifyReply,
    EndReason,
    Event,
    NoReply,
    OpenQuestion,
    Outcome,
    QuestionClosed,
    QuestionOpened,
    Session,
    ToolFinished,
)
from hermes.core.home import Home

HOSTS = st.lists(st.sampled_from(["sync", "later", "twice", "raise", "never"]), min_size=1, max_size=3)
_OUTCOME_TEXT = {Outcome.ANSWERED: "submitted", Outcome.CANCELLED: "cancelled", Outcome.UNDELIVERED: "undelivered",
                 Outcome.TIMED_OUT: "timed_out"}


def _clarify(n: int) -> dict:
    return {"tool_calls": [{"name": "clarify", "arguments": {"questions": [
        {"question": f"Pick {n}?", "choices": ["red", "blue"]}]}}]}


class Host:
    """Answers each question the way the script says; records every `answer` call's verdict."""

    def __init__(self, plans: list[str], session_holder: list[Session]) -> None:
        self.plans, self.session = list(plans), session_holder
        self.verdicts: dict[str, list[bool]] = {}
        self.kept: list[OpenQuestion] = []
        self.threads: list[threading.Thread] = []

    def _answer(self, question: OpenQuestion) -> None:
        self.verdicts.setdefault(question.id, []).append(question.answer(ClarifyReply({"q0": "blue (Recommended)"})))

    def __call__(self, question: OpenQuestion) -> None:
        plan = self.plans.pop(0) if self.plans else "sync"
        if plan == "sync":
            self._answer(question)
        elif plan == "twice":
            self._answer(question)
            self._answer(question)
        elif plan == "raise":
            raise RuntimeError("no terminal")
        elif plan == "later":
            thread = threading.Thread(target=lambda: (time.sleep(0.05), self._answer(question)))
            thread.start()
            self.threads.append(thread)
        else:  # never: the turn is interrupted; the host's late answer must be refused
            self.kept.append(question)
            threading.Timer(0.1, self.session[0].interrupt).start()


def run(tmp: Path, plans: list[str]) -> tuple[list[Event], list[dict], Host, EndReason]:
    home, work = tmp / "home", tmp / "work"
    home.mkdir(parents=True)
    work.mkdir()
    steps = [*(_clarify(n) for n in range(len(plans))), {"text": "thanks"}]
    server = fake_provider.serve(steps, tmp / "log.jsonl")
    holder: list[Session] = []
    host = Host(plans, holder)
    events: list[Event] = []
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home)}
        with Session.open(Home.at(home), environ=environ, cwd=work, ask=host) as session:
            holder.append(session)
            result = session.run_turn("ask me", events.append)
            rows = [dict(row) for row in session.transcript.messages]
        for question in host.kept:
            host.verdicts.setdefault(question.id, []).append(question.answer(NoReply(Outcome.ANSWERED)))
        for thread in host.threads:
            thread.join()
    finally:
        server.shutdown()
        server.server_close()
    return events, rows, host, result.reason


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(plans=HOSTS)
@example(plans=["twice", "never"])
@example(plans=["raise", "later"])
def test_each_question_opens_once_and_closes_once(tmp_path_factory, plans: list[str]) -> None:
    events, rows, host, reason = run(tmp_path_factory.mktemp("ask"), plans)
    opened = [e.question for e in events if isinstance(e, QuestionOpened)]
    closed = [e for e in events if isinstance(e, QuestionClosed)]
    assert sorted(q.id for q in opened) == sorted(c.id for c in closed), "a question did not close exactly once"
    assert len({q.id for q in opened}) == len(opened)
    for question in opened:
        open_at = next(i for i, e in enumerate(events) if isinstance(e, QuestionOpened) and e.question is question)
        close_at = next(i for i, e in enumerate(events) if isinstance(e, QuestionClosed) and e.id == question.id)
        assert question.call is not None
        call_id = question.call.id
        finished_at = next(i for i, e in enumerate(events) if isinstance(e, ToolFinished) and e.call.id == call_id)
        assert open_at < close_at < finished_at
        assert sum(host.verdicts.get(question.id, [])) <= 1, "two answers were both accepted"
        outcome = next(c.outcome for c in closed if c.id == question.id)
        result = next(row for row in rows if row.get("tool_call_id") == question.call.id)
        assert json.loads(result["content"])["outcome"] == _OUTCOME_TEXT[outcome]
        if outcome is Outcome.ANSWERED:
            assert json.loads(result["content"])["responses"][0]["user_response"] == "blue"
    if "never" in plans[:len(opened)]:
        assert reason is EndReason.INTERRUPTED
        assert any(c.outcome is Outcome.CANCELLED for c in closed)
    calls = [c["id"] for row in rows for c in row.get("tool_calls") or ()]
    assert sorted(calls) == sorted(row["tool_call_id"] for row in rows if row["role"] == "tool")


def test_without_a_host_clarify_says_it_cannot_ask(tmp_path: Path) -> None:
    """`main`'s wording when no surface can show the question."""
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    server = fake_provider.serve([_clarify(0), {"text": "ok"}], tmp_path / "log.jsonl")
    try:
        (home / "config.yaml").write_text("model:\n  provider: custom\n  default: fake-model\n"
                                          f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "HERMES_HOME": str(home)}
        events: list[Event] = []
        with Session.open(Home.at(home), environ=environ, cwd=work) as session:
            session.run_turn("ask me", events.append)
            rows = list(session.transcript.messages)
    finally:
        server.shutdown()
        server.server_close()
    assert not any(isinstance(e, QuestionOpened) for e in events)
    result = next(row for row in rows if row["role"] == "tool")
    assert json.loads(result["content"]) == {"error": "Clarify tool is not available in this execution context."}
