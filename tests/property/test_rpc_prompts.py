"""T12 (clarify/approval card lifecycle), server side: every question a turn asks is opened once
and closed once, as answered (by whichever client answered first), withdrawn (the turn was
stopped or ended) or expired (an approval nobody answered by its `expires_at`); the live state a
late client receives in a `reset` holds exactly the open ones; an answer to a closed question is
refused, never applied; the asker hears exactly how its question closed.

The agent is a stand-in that asks a scripted series of questions; Hypothesis picks how the user
reacts to each (answer, answer twice as two windows would, answer with the wrong kind, stop, let
it expire: three closers race for one card).
Baseline counterexample (desktop-tui-state.md T12): a replayed older request overwrote a newer
one in a slot keyed by session; here cards are keyed by prompt id and a closed id never reopens
(`@example`: two answers to one question, the second refused).
"""

import json
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.rpc.live.sessions import Ended, Host, Job, Live
from hermes.rpc.live.streams import Streams
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import (
    ApprovalAnswer,
    ApprovalPrompt,
    ClarifyAnswer,
    ClarifyPrompt,
    ClarifyQuestion,
    Epoch,
    Message,
    MessageId,
    PromptId,
    RequestId,
    SessionId,
    TextPart,
)
from hermes.store.admissions import Admissions
from hermes.store.db import Database
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state

SESSION = SessionId("s")
WHICH = (ClarifyQuestion(id="q0", question="Which one?"),)
PICK = ClarifyAnswer(answers={"q0": "a"})


class AskingAgent:
    def __init__(self, kinds: list[str], reactions: list[str] | None = None) -> None:
        self.kinds = kinds
        self.reactions = reactions or []
        self.answers: list[Any] = []
        self.asking = threading.Event()
        self.db: Database | None = None

    def run(self, job: Job, host: Host) -> Ended:
        # As the agent does: store the user row under the request id (creating the session), then begin.
        assert self.db is not None
        SessionStore(self.db).create(
            SessionRecord(id=job.session, source="test", model="m", started_at=1.0, cwd="/", profile_name="default",
                          user_id=None, system_prompt="p", tool_surface="[]", billing_provider="custom",
                          billing_base_url="http://x"),
            MessageRecord(role="user", content=job.text, timestamp=time.time(), uid=job.request))
        host.begin(Message(id=MessageId(job.request), role="user", parts=(TextPart(text=job.text),),
                           created_at=time.time()), True)
        for index, kind in enumerate(self.kinds):
            expiring = self.reactions[index % len(self.reactions)] == "expire" if self.reactions else False
            if kind == "approval":
                expires = time.time() + 0.05 if expiring else time.time() + 60
                build = lambda pid, e=expires: ApprovalPrompt(id=pid, turn=job.turn, call=None, title="Run rm?",  # noqa: E731
                                                              detail="rm x", expires_at=e)
            elif kind == "one_time":
                def build(pid: PromptId) -> ApprovalPrompt:
                    return ApprovalPrompt(id=pid, turn=job.turn, call=None, title="Confirm edit", detail="instructions",
                                          choices=("once", "deny"))
            else:
                build = lambda pid: ClarifyPrompt(id=pid, turn=job.turn, questions=WHICH)  # noqa: E731
            self.asking.set()
            self.answers.append(_ask(host, build))
            self.asking.clear()
            if job.cancel.is_set:
                return Ended("interrupted")
        return Ended("answered")


def _ask(host: Host, build: Any) -> Any:
    """As the agent's question handle does: the first settle wins and wakes the asker."""
    lock, done, box = threading.Lock(), threading.Event(), [None]

    def settle(answer: Any) -> bool:
        with lock:
            if done.is_set():
                return False
            box[0] = answer
            done.set()
            return True

    if host.open_prompt(build, settle) is None:
        return None
    done.wait()
    return box[0]


class Recorder:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    def deliver(self, text: str) -> None:
        self.frames.append(json.loads(text)["params"])


REACTIONS = st.sampled_from(["answer", "answer_twice", "wrong_kind", "stop", "expire"])


@settings(max_examples=40, deadline=None)
@given(kinds=st.lists(st.sampled_from(["approval", "clarify"]), min_size=1, max_size=4),
       reactions=st.lists(REACTIONS, min_size=4, max_size=4))
@example(kinds=["clarify"], reactions=["answer_twice", "answer", "answer", "answer"])
@example(kinds=["approval", "approval"], reactions=["expire", "answer", "expire", "answer"])
def test_each_question_opens_once_and_closes_once(kinds: list[str], reactions: list[str]) -> None:
    with tempfile.TemporaryDirectory() as directory:
        db = open_state(Path(directory))
        streams, recorder, agent = Streams(Epoch("e")), Recorder(), AskingAgent(kinds, reactions)
        agent.db = db
        live = Live(streams, Admissions(db), agent, epoch=1)
        streams.follow(SESSION, recorder, None, None)
        live.send(Send(session=SESSION, request=RequestId("r"), text="go", create=NewSession()), lambda _s: False)
        refused = 0
        for index, _kind in enumerate(kinds):
            if not _wait(lambda: bool(streams.state(SESSION).prompts) or live.running(SESSION) is None):
                break
            if live.running(SESSION) is None:
                break
            prompt = streams.state(SESSION).prompts[0]
            if reactions[index % len(reactions)] == "expire" and prompt.kind == "approval":
                _wait(lambda p=prompt.id: p not in {q.id for q in streams.state(SESSION).prompts})
                assert not live.respond(SESSION, prompt.id, ApprovalAnswer(decision="once"))  # too late
                refused += 1
                continue
            answer = ApprovalAnswer(decision="once") if prompt.kind == "approval" else PICK
            wrong = PICK if prompt.kind == "approval" else ApprovalAnswer(decision="deny")
            match reactions[index % len(reactions)]:
                case "answer":
                    assert live.respond(SESSION, prompt.id, answer)
                case "answer_twice":
                    assert live.respond(SESSION, prompt.id, answer)
                    refused += not live.respond(SESSION, prompt.id, answer)
                case "wrong_kind":
                    try:
                        live.respond(SESSION, prompt.id, wrong)
                    except ValueError:
                        refused += 1
                    assert live.respond(SESSION, prompt.id, answer)
                case "stop" | "expire":  # a clarify never expires: stop it instead
                    live.interrupt(SESSION, None)
            _wait(lambda p=prompt.id: p not in {q.id for q in streams.state(SESSION).prompts})
        live.join(timeout=10)
        db.close()
    kinds_seen = [f["event"]["kind"] for f in recorder.frames]
    opened = [f["event"]["prompt"]["id"] for f in recorder.frames if f["event"]["kind"] == "prompt.opened"]
    closed = [f["event"]["prompt"] for f in recorder.frames if f["event"]["kind"] == "prompt.closed"]
    assert len(opened) == len(set(opened)) and sorted(opened) == sorted(closed), (opened, closed)
    assert "turn.finished" in kinds_seen and streams.state(SESSION).prompts == ()
    outcomes = [f["event"]["outcome"] for f in recorder.frames if f["event"]["kind"] == "prompt.closed"]
    heard = [a if a in ("withdrawn", "expired") else "answered" for a in agent.answers if a is not None]
    assert heard == outcomes  # the asker hears exactly how each card closed
    expected = [r for r, kind in zip([reactions[i % len(reactions)] for i in range(len(opened))], kinds, strict=False)]
    assert refused == sum(1 for r, kind in zip(expected, kinds, strict=False)
                          if r in ("answer_twice", "wrong_kind") or (r == "expire" and kind == "approval"))
    for frame in recorder.frames:  # a closed id is never reopened after its close
        if frame["event"]["kind"] == "prompt.opened":
            later = recorder.frames[recorder.frames.index(frame):]
            assert sum(1 for f in later if f["event"].get("prompt") == frame["event"]["prompt"]["id"]) == 1


def _wait(condition: Any, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.002)
    return False



def test_unoffered_decisions_leave_the_prompt_open_for_a_valid_answer(tmp_path: Path) -> None:
    db = open_state(tmp_path)
    streams, recorder, agent = Streams(Epoch("e")), Recorder(), AskingAgent(["one_time"])
    agent.db = db
    live = Live(streams, Admissions(db), agent, epoch=1)
    streams.follow(SESSION, recorder, None, None)
    try:
        live.send(Send(session=SESSION, request=RequestId("r"), text="go", create=NewSession()), lambda _s: False)
        assert _wait(lambda: bool(streams.state(SESSION).prompts))
        prompt, = streams.state(SESSION).prompts
        for decision in ("always", "session"):
            with pytest.raises(ValueError, match="not offered"):
                live.respond(SESSION, prompt.id, ApprovalAnswer(decision=decision))
            assert streams.state(SESSION).prompts[0].id == prompt.id
            assert not agent.answers
        grant = ApprovalAnswer(decision="once")
        assert live.respond(SESSION, prompt.id, grant)
        assert not live.respond(SESSION, prompt.id, grant)
        assert _wait(lambda: agent.answers == [grant])
        assert [f["event"]["outcome"] for f in recorder.frames if f["event"]["kind"] == "prompt.closed"] == ["answered"]
    finally:
        live.interrupt(SESSION, None)
        live.join(timeout=10)
        db.close()
