"""The background memory/skill review against two of `notes/bugclasses/agent-loop-cache.md`'s classes,
and its own "one at a time".

- RV1 (AC5, and `main`'s "curator takeover": a fork sharing the session id wrote its harness turn
  into the real session, which the next live turn read as a standing instruction): whatever the
  review fork does, the parent's transcript and its stored rows are byte for byte what the turns
  left, and the next turn's request carries none of the fork's rows.
- RV2 (AC3): the fork's first request is the parent's next request (system message with its
  overlay, tools[], every other body field, the history) with only the last user message differing.
- RV3: at most one review runs per conversation at a time, however starts race.

RV1 and RV2 drive a real `Session` (real home, `state.db`, memory files; HTTP to the scripted
provider): generated turns (plain answers and tool rounds, replies with stray whitespace a sanitizer
would strip), a host context in the overlay or none, a generated fork script (memory writes,
refused tools, a read, a forbidden memory removal). RV3 exercises `review.runner.Reviews` directly:
two starts racing is a thread interleaving a session's single-threaded turns cannot be steered into
reliably, so the runner itself is driven from several threads (the one internal unit tested here).
Broken variants and their failures: `_refs/tmp/agent2/rev/broken/`.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from tests.e2e import fake_provider

from hermes.agent import Session, SessionOptions
from hermes.agent.review.notices import ReviewSaved
from hermes.agent.review.runner import Reviews
from hermes.core.home import Home
from hermes.model import Cancel

PROMPT_HEAD = "Review the conversation above"
TERMINAL = {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hi"}}]}
FORK_CALLS = {
    "add": {"tool_calls": [{"name": "memory", "arguments": {"target": "memory", "operations": [
        {"action": "add", "content": "User likes green tea."}]}}]},
    "remove": {"tool_calls": [{"name": "memory", "arguments": {"target": "memory", "operations": [
        {"action": "remove", "old_text": "green tea"}]}}]},
    "refused": TERMINAL,
    "read": {"tool_calls": [{"name": "read_file", "arguments": {"path": "notes.txt"}}]},
}
turns = st.lists(st.tuples(st.booleans(), st.sampled_from(["Noted.", "Noted.  ", " Sure.\n"])), min_size=1, max_size=3)
forks = st.lists(st.sampled_from(sorted(FORK_CALLS)), max_size=3)
contexts = st.sampled_from(["", "Channel: #ops. Be brief."])


def _settle(timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while any(t.name == "bg-review" for t in threading.enumerate()) and time.monotonic() < deadline:
        time.sleep(0.02)


def converse(tmp: Path, plan: list[tuple[bool, str]], fork: list[str], context: str) -> dict[str, Any]:
    home, work, log = tmp / "home", tmp / "work", tmp / "requests.jsonl"
    home.mkdir(parents=True)
    work.mkdir()
    (work / "notes.txt").write_text("green tea\n")
    steps: list[dict[str, Any]] = []
    for tools, reply in plan:
        steps += [TERMINAL, {"text": reply}] if tools else [{"text": reply}]
    steps += [FORK_CALLS[name] for name in fork] + [{"text": "Nothing to save."}, {"text": "Next answer."}]
    server = fake_provider.serve(steps, log, "Fake title")
    try:
        (home / "config.yaml").write_text(
            "model:\n  provider: custom\n  default: fake-model\n"
            f"  base_url: http://127.0.0.1:{server.server_address[1]}/v1\n"
            f"memory:\n  nudge_interval: {len(plan)}\nskills:\n  creation_nudge_interval: 0\n")
        environ = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp), "HERMES_HOME": str(home), "TZ": "UTC"}
        with Session.open(Home.at(home), environ=environ, cwd=work,
                          options=SessionOptions(source="cli", context=context)) as session:
            for n, (_tools, _reply) in enumerate(plan):
                session.run_turn(f"turn {n}")
            left = json.dumps(session.transcript.messages, sort_keys=True)
            _settle()
            after_review = json.dumps(session.transcript.messages, sort_keys=True)
            with sqlite3.connect(home / "state.db") as db:
                stored = db.execute("SELECT role, content FROM messages WHERE session_id = ? ORDER BY id",
                                    (session.id,)).fetchall()
            rows = len(session.transcript.messages)
            session.run_turn("next")
            _settle()
    finally:
        server.shutdown()
        server.server_close()
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
    chats = [b for b in bodies if b.get("tools")]
    return {"left": left, "after_review": after_review, "stored": stored, "rows": rows, "chats": chats}


def _is_fork(body: dict[str, Any]) -> bool:
    return any(str(m.get("content") or "").startswith(PROMPT_HEAD) for m in body["messages"] if m["role"] == "user")


@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@example(plan=[(False, "Noted.  ")], fork=["add", "remove"], context="")
@given(plan=turns, fork=forks, context=contexts)
def test_fork_never_writes_into_the_parent(tmp_path_factory: Any, plan: list[tuple[bool, str]], fork: list[str],
                                           context: str) -> None:
    """RV1 (AC5): the parent's rows, live and stored, are what the turns left; the next turn sends none
    of the fork's rows."""
    seen = converse(tmp_path_factory.mktemp("rv1"), plan, fork, context)
    assert seen["after_review"] == seen["left"]
    assert len(seen["stored"]) == seen["rows"]
    assert not any(PROMPT_HEAD in str(content) for _role, content in seen["stored"])
    following = seen["chats"][-1] if not _is_fork(seen["chats"][-1]) else seen["chats"][-2]
    assert not _is_fork(following)
    assert not any(m.get("content") == "Nothing to save." for m in following["messages"])


@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@example(plan=[(False, "Noted.")], fork=[], context="Channel: #ops. Be brief.")
@given(plan=turns, fork=forks, context=contexts)
def test_fork_extends_the_parents_next_request(tmp_path_factory: Any, plan: list[tuple[bool, str]],
                                               fork: list[str], context: str) -> None:
    """RV2 (AC3): fork's first request = the parent's next request but for the newest user message."""
    seen = converse(tmp_path_factory.mktemp("rv2"), plan, fork, context)
    first = next(n for n, body in enumerate(seen["chats"]) if _is_fork(body))
    following = next(body for body in seen["chats"][first:] if not _is_fork(body))
    review = seen["chats"][first]
    assert review["messages"][:-1] == following["messages"][:-1]
    assert {k: v for k, v in review.items() if k != "messages"} == {k: v for k, v in following.items()
                                                                       if k != "messages"}


@settings(max_examples=30, deadline=None)
@example(starts=[(0.0, 0.05), (0.0, 0.05)])
@given(starts=st.lists(st.tuples(st.floats(0, 0.02), st.floats(0, 0.04)), min_size=2, max_size=5))
def test_at_most_one_review_runs(starts: list[tuple[float, float]]) -> None:
    """RV3: whatever the interleaving of starts, never two reviews sending requests at once."""
    reviews, lock = Reviews(), threading.Lock()
    running, peak = [0], [0]

    def work_for(duration: float):
        def work(cancel: Cancel):
            with lock:
                running[0] += 1
                peak[0] = max(peak[0], running[0])
            cancel.wait(duration)
            with lock:
                running[0] -= 1
            return lambda: ReviewSaved(())
        return work

    def starter(delay: float, duration: float) -> None:
        time.sleep(delay)
        reviews.start(work_for(duration))

    threads = [threading.Thread(target=starter, args=pair) for pair in starts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    deadline = time.monotonic() + 5
    while not reviews.join(0.1) and time.monotonic() < deadline:
        pass
    assert peak[0] <= 1
