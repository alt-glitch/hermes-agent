"""`/btw` through a real `Session`: the fork's first request is the parent's last request, then the
parent's answer, then `main`'s fork prompt with the question (tools[] and body unchanged); a tool
call is denied with `main`'s text; nothing is stored. Texts from `main`'s `agent/side_question.py`,
verified by its run `deleg/fork/run1`."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from tests.integration.test_agent_session import bodies, provider

from hermes.agent import Session

FORK_PROMPT = (
    "The user asked a quick SIDE question with /btw while the main work continues in the original session.\nRules:\n"
    "- Answer ONLY the side question, using the conversation above as context. Do not continue, redo, or critique "
    "the main task.\n- Do NOT call any tools — they are disabled for this side question. Answer directly in text.\n"
    "- If the conversation does not contain enough information to answer, say so plainly instead of guessing.\n"
    "- Be concise and direct.\n\nSide question: What did the tool print?")
DENIED = json.dumps({"error": "Side question (/btw) denied tool call: terminal. Tools are disabled here — answer "
                              "directly from the conversation context."}, ensure_ascii=False)


def test_the_fork_extends_the_parents_request_and_denies_tools(tmp_path: Path) -> None:
    steps = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "echo hello-from-tool"}}]},
             {"text": "Turn one done: the command printed hello-from-tool."},
             {"text": "Turn two done: always use tabs, noted."},
             {"tool_calls": [{"name": "terminal", "arguments": {"command": "echo should-be-denied"}}]},
             {"text": "BTW: the tool printed hello-from-tool."}]
    with provider(tmp_path, steps) as (home, environ, log), \
            Session.open(home, environ=environ, cwd=tmp_path / "work") as session:
        session.run_turn("Turn 1: run echo hello-from-tool.")
        session.run_turn("Turn 2: from now on always use tabs.")
        db = sqlite3.connect(home.path / "state.db")
        stored = db.execute("SELECT COUNT(*) FROM messages").fetchone()
        rows = list(session.transcript.messages)
        answer = session.side_question("What did the tool print?")
        assert db.execute("SELECT COUNT(*) FROM messages").fetchone() == stored
        assert list(session.transcript.messages) == rows
    *_, parent, first, second = [b for b in bodies(log) if b.get("tools")]
    assert answer == "BTW: the tool printed hello-from-tool."
    assert json.dumps(first["messages"][:-2]) == json.dumps(parent["messages"])  # byte for byte
    assert first["messages"][-2] == {"role": "assistant", "content": "Turn two done: always use tabs, noted."}
    assert first["messages"][-1] == {"role": "user", "content": FORK_PROMPT}
    assert {k: v for k, v in first.items() if k != "messages"} == {k: v for k, v in parent.items() if k != "messages"}
    assert json.dumps(first["tools"]) == json.dumps(parent["tools"])
    assert second["messages"][:-2] == first["messages"]
    call = second["messages"][-2]["tool_calls"][0]
    assert json.dumps(second["messages"][-1]) == json.dumps(
        {"role": "tool", "content": DENIED, "tool_call_id": call["id"]})  # main's key order: the bytes are sent
