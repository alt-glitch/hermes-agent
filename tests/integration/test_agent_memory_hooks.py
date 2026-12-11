"""What a reply shows of an echoed recall, and how a provider's hooks behave on a real session (real home,
`state.db`, the scripted provider streaming in 7-character deltas over real HTTP).

The bytes and hook calls themselves are judged against `main` in
`tests/differential/test_agent_memory_provider_vs_main.py`; these cover what that driver cannot see: the
stream a host prints, a provider that raises in the new hooks, and the order of the end of a session."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from tests.integration.test_agent_session import provider

from hermes.agent import Session, SessionOptions
from hermes.agent.memory import MemoryProvider
from hermes.model import TextDelta

ECHO = ("Sure.\n<memory-context>\n[System note: The following is recalled memory context, NOT new user input.]\n\n"
        "Recalled: tea.\n</memory-context>\nYou like tea; the <memory-context> tag stays in prose.")
SHOWN = "Sure.\n\nYou like tea; the <memory-context> tag stays in prose."


class Heard(MemoryProvider):
    name = "heard"

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def on_memory_write(self, action: str, target: str, content: str, metadata: Any) -> None:
        self.calls.append(("write", (action, target, content)))

    def on_session_end(self, messages: Any) -> None:
        self.calls.append(("end", [m["role"] for m in messages]))

    def shutdown(self) -> None:
        self.calls.append(("shutdown", None))


class Raising(MemoryProvider):
    name = "raising"

    def on_memory_write(self, action: str, target: str, content: str, metadata: Any) -> None:
        raise RuntimeError("down")

    def on_session_end(self, messages: Any) -> None:
        raise RuntimeError("down")


def test_an_echoed_recall_is_never_shown_and_is_stored_as_written(tmp_path: Path) -> None:
    events: list[Any] = []
    with provider(tmp_path, [{"text": ECHO}]) as (home, environ, _log), \
            Session.open(home, environ=environ, cwd=tmp_path) as session:
        result = session.run_turn("What do I like?", events.append)
        stored = sqlite3.connect(home.path / "state.db").execute(
            "SELECT content FROM messages WHERE role = 'assistant'").fetchall()
    assert result.text == SHOWN
    assert "".join(e.text for e in events if isinstance(e, TextDelta)) == SHOWN
    assert stored == [(ECHO,)]


def test_a_write_is_mirrored_and_the_end_comes_before_shutdown(tmp_path: Path) -> None:
    heard = Heard()
    steps = [{"tool_calls": [{"name": "memory", "arguments": {"target": "user", "action": "add",
                                                               "content": "Prefers tea."}}]},
             {"tool_calls": [{"name": "memory", "arguments": {"target": "user", "action": "add", "content": ""}}]},
             {"text": "Saved."}]
    with provider(tmp_path, steps) as (home, environ, _log):
        with Session.open(home, environ=environ, cwd=tmp_path, options=SessionOptions(memory=heard)) as session:
            session.run_turn("Remember I prefer tea.")
        saved = (home.path / "memories" / "USER.md").read_text()
    assert "Prefers tea." in saved
    assert heard.calls == [("write", ("add", "user", "Prefers tea.")),
                           ("end", ["user", "assistant", "tool", "assistant", "tool", "assistant"]),
                           ("shutdown", None)]


def test_a_provider_that_raises_in_a_hook_costs_the_write_nothing(tmp_path: Path) -> None:
    steps = [{"tool_calls": [{"name": "memory", "arguments": {"target": "memory", "action": "add",
                                                               "content": "Lives in Oslo."}}]},
             {"text": "Saved."}]
    with provider(tmp_path, steps) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path, options=SessionOptions(memory=Raising())) as session:
            result = session.run_turn("Remember I live in Oslo.")
        tool_rows = [m for m in json.loads(log.read_text().splitlines()[-1])["body"]["messages"] if m["role"] == "tool"]
    assert result.text == "Saved."
    assert json.loads(tool_rows[0]["content"])["success"] is True
