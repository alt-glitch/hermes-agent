"""An external memory provider on a real session (real home, `state.db`, the scripted provider over real
HTTP): its recall rides only on what the model is sent for the message it was recalled for, every later
request (and a resumed session's) replays those bytes, the store keeps the user's words; a provider that
raises costs the turn nothing."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

from tests.integration.test_agent_session import bodies, provider

from hermes.agent import EndReason, Session, SessionOptions
from hermes.agent.memory import RECALL_NOTE, MemoryProvider


class Recall(MemoryProvider):
    name = "recall"

    def __init__(self) -> None:
        self.synced: list[tuple[str, str]] = []
        self.done = threading.Event()
        self.closed = False

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        return f"Recalled for: {query}"

    def sync_turn(self, user: str, assistant: str, *, session_id: str = "") -> None:
        self.synced.append((user, assistant))
        self.done.set()

    def shutdown(self) -> None:
        self.closed = True


class Broken(MemoryProvider):
    name = "broken"

    def system_prompt_block(self) -> str:
        raise RuntimeError("down")

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        raise RuntimeError("down")

    def sync_turn(self, user: str, assistant: str, *, session_id: str = "") -> None:
        raise RuntimeError("down")


def users(body: dict[str, Any]) -> list[str]:
    return [str(m["content"]) for m in body["messages"] if m["role"] == "user"]


def test_the_recall_rides_its_message_and_is_replayed_byte_for_byte(tmp_path: Path) -> None:
    recall = Recall()
    steps = [{"text": "one"}, {"text": "two"}, {"text": "three"}]
    with provider(tmp_path, steps) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path, options=SessionOptions(memory=recall)) as session:
            session.run_turn("What did I say about tea?")
            session.run_turn("And about coffee?")
            session_id = session.id
        with Session.resume(home, session_id, environ=environ, options=SessionOptions(memory=Recall())) as again:
            again.run_turn("ok")
        first, second, third = (users(b) for b in bodies(log))
        with sqlite3.connect(home.path / "state.db") as db:
            stored = db.execute("SELECT content, api_content FROM messages WHERE role = 'user' ORDER BY id").fetchall()
    opened = f'<hermes-notice kind="memory-recall" intent="inform">\n{RECALL_NOTE}\n\n'
    assert first == ["What did I say about tea?\n\n" + opened + "Recalled for: What did I say about tea?"
                     "\n</hermes-notice>"]
    assert second[0] == first[0] and second[1].startswith("And about coffee?\n\n" + opened)
    assert third[:2] == second and third[2] == "ok"   # "ok" is trivial: nothing recalled
    assert [content for content, _ in stored] == ["What did I say about tea?", "And about coffee?", "ok"]
    assert [api for _, api in stored] == [first[0], second[1], None]
    assert recall.synced == [("What did I say about tea?", "one"), ("And about coffee?", "two")]
    assert recall.closed


def test_a_provider_that_raises_costs_the_turn_nothing(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "fine"}]) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path, options=SessionOptions(memory=Broken())) as session:
        result = session.run_turn("Tell me about tea.")
        assert (result.reason, result.text) == (EndReason.ANSWER, "fine")
        assert users(bodies(log)[0]) == ["Tell me about tea."]
