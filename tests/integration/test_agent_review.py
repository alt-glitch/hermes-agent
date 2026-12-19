"""The background review through a real `Session` (real home, `state.db`, memory files, HTTP to the
scripted provider): when it runs and when it does not, that a person's next turn is never held up
by it, that a resumed conversation keeps counting, and what an unattended review may not do.
"""

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import fake_provider
from tests.integration.waiting import until

from hermes.agent import Refined, Session, SessionOptions
from hermes.agent.review.runner import CANCEL_WAIT
from hermes.core.home import Home

PROMPT_HEAD = "Review the conversation above"
MEMORY_ONLY = "memory:\n  nudge_interval: 1\nskills:\n  creation_nudge_interval: 0\n"


def _settle(timeout: float = 30.0) -> None:
    until(lambda: not any(t.name == "bg-review" for t in threading.enumerate()), timeout=timeout,
          why="the background review never ended")


class Rig:
    def __init__(self, tmp: Path, steps: list[dict[str, Any]], config: str) -> None:
        self.home, self.work, self.log = tmp / "home", tmp / "work", tmp / "requests.jsonl"
        self.home.mkdir(parents=True, exist_ok=True)
        self.work.mkdir(exist_ok=True)
        self.server = fake_provider.serve(steps, self.log, "Fake title")
        (self.home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{self.server.server_address[1]}/v1\n{config}")
        self.environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(self.home)}
        self.lines: list[str] = []

    def open(self, **options: Any) -> Session:
        session = Session.open(Home.at(self.home), environ=self.environ, cwd=self.work,
                               options=SessionOptions(source="cli", **options))
        session.on_review(lambda saved: self.lines.append(saved.summary()))
        return session

    def chats(self) -> list[dict[str, Any]]:
        if not self.log.exists():
            return []
        bodies = [json.loads(line)["body"] for line in self.log.read_text().splitlines() if line]
        return [b for b in bodies if b.get("tools")]

    def forks(self) -> list[dict[str, Any]]:
        return [b for b in self.chats() if any(str(m.get("content") or "").startswith(PROMPT_HEAD)
                                               for m in b["messages"] if m["role"] == "user")]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def rig(tmp_path: Path):
    made: list[Rig] = []

    def make(steps: list[dict[str, Any]], config: str = MEMORY_ONLY) -> Rig:
        made.append(Rig(tmp_path / str(len(made)), steps, config))
        return made[-1]

    yield make
    for each in made:
        each.close()


def test_next_turn_is_not_held_up_by_a_review(rig) -> None:
    """The review's request hangs; the next turn cuts it at once and answers; nothing is written,
    shown, or sent again by the cut review."""
    hung = threading.Event()   # the review's request is held until the test ends (its handler thread then returns)
    r = rig([{"text": "Noted."}, {"text": "", "until": hung}, {"text": "Sure."}, {"text": "Nothing to save."}])
    try:
        with r.open() as session:
            session.run_turn("I like green tea.")
            until(lambda: len(r.chats()) >= 2, timeout=30, why="the review never asked the model")
            started = time.monotonic()
            result = session.run_turn("And biscuits.")
            took = time.monotonic() - started
            _settle()
    finally:
        hung.set()
    assert result.text == "Sure."
    assert took < CANCEL_WAIT + 1.5
    assert len(r.forks()) == 2          # the cut one, then the review after the second turn
    assert r.lines == []
    assert not (r.home / "memories" / "MEMORY.md").exists()


@pytest.mark.parametrize("how", ["oneshot", "host opted out", "config off"])
def test_no_review_where_nobody_is_told(rig, how: str) -> None:
    config = MEMORY_ONLY + ("auxiliary:\n  background_review:\n    enabled: false\n" if how == "config off" else "")
    r = rig([{"text": "Noted."}, {"text": "Nothing to save."}], config)
    options = {"oneshot": True} if how == "oneshot" else {"background_review": False} if how == "host opted out" else {}
    with r.open(**options) as session:
        session.run_turn("I like green tea.")
        _settle()
    assert len(r.chats()) == 1


def test_a_resumed_conversation_keeps_counting(rig) -> None:
    """Every third user turn, across a close and a resume (`main` counts the stored turns)."""
    r = rig([{"text": "One."}, {"text": "Two."}, {"text": "Three."}, {"text": "Nothing to save."}],
            "memory:\n  nudge_interval: 3\nskills:\n  creation_nudge_interval: 0\n")
    with r.open() as session:
        session.run_turn("one")
        session.run_turn("two")
        session_id = session.id
    assert r.forks() == []
    with Session.resume(Home.at(r.home), session_id, environ=r.environ, cwd=r.work) as session:
        session.run_turn("three")
        _settle()
    assert len(r.forks()) == 1
    assert r.forks()[0]["messages"][-2] == {"role": "assistant", "content": "Three."}


def test_the_conversation_writing_memory_restarts_the_count(rig) -> None:
    """`main` resets the memory count when the conversation itself calls `memory`."""
    write = {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "operations": [
        {"action": "add", "content": "Name is Ana."}]}}]}
    r = rig([write, {"text": "Noted."}, {"text": "Two."}, {"text": "Three."}, {"text": "Nothing to save."}],
            "memory:\n  nudge_interval: 2\nskills:\n  creation_nudge_interval: 0\n")
    with r.open() as session:
        session.run_turn("I am Ana")
        session.run_turn("two")
        _settle()
        assert r.forks() == []
        session.run_turn("three")
        _settle()
    assert len(r.forks()) == 1


def test_skill_review_counts_model_requests(rig) -> None:
    """Two plain answers are two requests: the skill review after the second, with its own prompt
    and without the memory tool."""
    r = rig([{"text": "A."}, {"text": "B."}, {"text": "Nothing to save."}],
            "memory:\n  nudge_interval: 0\nskills:\n  creation_nudge_interval: 2\n")
    with r.open() as session:
        session.run_turn("one")
        _settle()
        assert r.forks() == []
        session.run_turn("two")
        _settle()
    prompt = r.forks()[0]["messages"][-1]["content"]
    assert prompt.startswith("Review the conversation above and update the skill library.")
    assert prompt.endswith("You can only call skill management tools. Other tools will be denied at runtime "
                           "— do not attempt them.")


@pytest.mark.parametrize("blocked", [False, True], ids=["waiting-for-review", "stage-failed"])
def test_an_unattended_review_may_not_remove_memory(rig, blocked: bool) -> None:
    remove = {"tool_calls": [{"name": "memory", "arguments": {"target": "memory", "operations": [
        {"action": "remove", "old_text": "green tea"}]}}]}
    r = rig([{"text": "Noted."}, remove, {"text": "Done."}])
    (r.home / "memories").mkdir()
    (r.home / "memories" / "MEMORY.md").write_text("User likes green tea.")
    if blocked:
        (r.home / "pending").write_text("unavailable")
    with r.open() as session:
        session.run_turn("I like green tea.")
        _settle()
    assert (r.home / "memories" / "MEMORY.md").read_text() == "User likes green tea."
    result = json.loads(r.forks()[-1]["messages"][-1]["content"])
    if not blocked:
        assert result["success"] and result["staged"] and result["proposal_staged"]
        proposal = r.home / "pending" / "memory" / f"{result['pending_id']}.json"
        data = json.loads(proposal.read_text())
        assert data["origin"] == "background_review"
        assert data["payload"]["operations"][0]["matched_entry"] == "User likes green tea."
        assert len(r.lines) == 1 and "/memory pending" in r.lines[0]
        return
    assert result == {"error": "Background review may not delete memory entries ('patch'/'remove', including in a "
                               "batch); 'add' is still available.", "success": False}
    assert r.lines == []


def test_interrupt_stops_a_running_review(rig) -> None:
    hung = threading.Event()   # the review's request is held until the test ends (its handler thread then returns)
    r = rig([{"text": "Noted."}, {"text": "", "until": hung}, {"text": "Saved."}])
    try:
        with r.open() as session:
            session.run_turn("I like green tea.")
            until(lambda: len(r.chats()) >= 2, timeout=30, why="the review never asked the model")
            assert session.interrupt() is False     # no turn was running
            _settle(timeout=CANCEL_WAIT + 2)
            assert not any(t.name == "bg-review" for t in threading.enumerate())
        assert len(r.chats()) == 2
    finally:
        hung.set()


def test_refine_reviews_now_with_the_persons_focus_even_when_reviews_are_off(rig) -> None:
    """`/refine <focus>` (main's explicit review, #87250: `enabled: false` stops only automatic reviews): the fork
    starts at once, its prompt ends with main's focus paragraph, and what it saves is reported."""
    r = rig([{"text": "Noted."},
             {"tool_calls": [{"name": "memory", "arguments": {"target": "memory", "operations": [
                 {"action": "add", "content": "Prefers green tea."}]}}]},
             {"text": "Saved."}],
            "auxiliary:\n  background_review:\n    enabled: false\n")
    with r.open() as session:
        assert session.refine("remember drinks") is Refined.EMPTY
        session.run_turn("I drink green tea.")
        _settle()
        assert r.forks() == []                         # reviews are off: nothing by itself
        assert session.refine("remember drinks") is Refined.STARTED
        _settle()
    forks = r.forks()
    assert len(forks) >= 1
    prompt = next(str(m["content"]) for m in forks[0]["messages"]
                  if str(m.get("content") or "").startswith(PROMPT_HEAD))
    # main's order: the focus paragraph, then the tool rule (`_run_review_in_thread` appends it to the prompt)
    assert ("\n\nThe user explicitly requested this review with the following focus — prioritize it over the "
            "general instructions above:\nremember drinks\n\nYou can only call memory and skill management tools. "
            "Other tools will be denied at runtime — do not attempt them.") in prompt
    assert "Prefers green tea." in (r.home / "memories" / "MEMORY.md").read_text()
    assert r.lines and "memory" in r.lines[0].lower()
