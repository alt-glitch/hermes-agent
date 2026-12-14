"""`message_agent` and Bot Mode's prompt section are offered only where a door into teammates' Bot Chats exists.

The gateway hands its sessions that door (`SessionOptions.bot_door`); here a recording door stands in for it. On a
Bot Mode install (a root with a named profile `scribe`), the root's Bot Chat (made as the gateway makes it,
`botchat.ensure`) opened with the door has the teammate section in its prompt (and the time zone where the start
date was: the conversation lasts months) and the tool in its tools, and the
model's call reaches the door as one signed message to @scribe; the door's ack is the tool's result. Without a door
(the terminal's `hermes chat -c "Bot Chat"`), neither is offered: main admits a teammate's message only through a
live owner, so offering the tool there would only tell the model to resend.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from tests.e2e import fake_provider

from hermes.agent.session import Session, SessionOptions
from hermes.core.home import Home
from hermes.gateway.bots.botchat import ensure
from hermes.store.sessions import open_state
from hermes.tools.bots.message import Gate, Route
from hermes.tools.bots.roster import PROTOCOL_HEADING

HERMES = Path(sys.executable).with_name("hermes")
CALL = {"tool_calls": [{"name": "message_agent", "arguments": {"target": "scribe", "message": "Draft it.",
                                                               "expecting": "a title"}}]}


class Door:
    def __init__(self) -> None:
        self.sent: list[tuple[Route, str, bool]] = []

    def gate(self, routes: list[Route], body: str) -> Gate:
        return Gate()

    def deliver(self, route: Route, text: str, reply: bool) -> dict[str, Any]:
        self.sent.append((route, text, reply))
        return {"status": "queued", "delivery_id": "d1", "to": route.label}

    def cancel(self, delivery_id: str, target: str) -> dict[str, Any]:
        return {"status": "cancelled", "delivery_id": delivery_id}


def _root(tmp_path: Path, port: int) -> Path:
    root = tmp_path / "root"
    root.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")} | {"HERMES_HOME": str(root)}
    assert subprocess.run([str(HERMES), "profile", "create", "scribe"], env=env, capture_output=True).returncode == 0
    (root / "profile.yaml").write_text("ui_meta:\n  hermes-bots:\n    title: Chief\n")
    (root / "config.yaml").write_text(f"model:\n  provider: custom\n  default: fake\n"
                                      f"  base_url: http://127.0.0.1:{port}/v1\n")
    (root / ".env").write_text("OPENAI_API_KEY=sk-fake\n")
    return root


def test_with_a_door_the_bot_chat_offers_it_and_the_call_reaches_the_door(tmp_path: Path) -> None:
    log = tmp_path / "model.jsonl"
    model = fake_provider.serve([CALL, {"text": "Asked scribe."}], log)
    try:
        root = _root(tmp_path, model.server_address[1])
        db = open_state(root)
        try:
            chat = ensure(db)
        finally:
            db.close()
        door = Door()
        environ = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "OPENAI_API_KEY": "sk-fake"}
        # An empty Bot Chat row opens as a new conversation under its id, as the server's engine opens it.
        with Session.open(Home.at(root), environ=environ, cwd=tmp_path, session_id=chat,
                          options=SessionOptions(bot_door=door)) as session:
            result = session.run_turn("Ask scribe for a title.")
    finally:
        model.shutdown()
        model.server_close()
    assert result.text == "Asked scribe."
    sent = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    prompt = sent[0]["messages"][0]["content"]
    assert PROTOCOL_HEADING in prompt and "Timezone: " in prompt and "Conversation started:" not in prompt
    assert "message_agent" in {t["function"]["name"] for t in sent[0]["tools"]}
    assert door.sent == [(Route("local", "scribe", "@scribe"),
                          "Message from 🤖 Chief (@hermes): Draft it.\n\nReply needed: a title", True)]
    ack = json.loads(next(m["content"] for m in sent[1]["messages"] if m["role"] == "tool"))
    assert ack == {"status": "queued", "delivery_id": "d1", "to": "@scribe"}


def test_without_a_door_neither_is_offered(tmp_path: Path) -> None:
    log = tmp_path / "model.jsonl"
    model = fake_provider.serve([{"text": "Hi."}], log)
    try:
        root = _root(tmp_path, model.server_address[1])
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env |= {"HERMES_HOME": str(root), "TZ": "UTC", "HOME": str(tmp_path)}
        done = subprocess.run([str(HERMES), "chat", "-c", "Bot Chat", "--create-if-missing", "-Q", "-q", "hello"],
                              env=env, cwd=tmp_path, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=120, check=False)
    finally:
        model.shutdown()
        model.server_close()
    assert done.returncode == 0, done.stdout + done.stderr
    body = json.loads(log.read_text().splitlines()[0])["body"]
    assert PROTOCOL_HEADING not in body["messages"][0]["content"]
    assert "message_agent" not in {t["function"]["name"] for t in body.get("tools", [])}


def test_with_a_door_a_conversation_that_is_not_the_bot_chat_offers_neither(tmp_path: Path) -> None:
    """The gateway hands every conversation a door; only the Bot Chat may use it (main's message_agent_authorized:
    the session title is `Bot Chat` on a Bot Mode install)."""
    log = tmp_path / "model.jsonl"
    model = fake_provider.serve([{"text": "Hi."}], log)
    try:
        root = _root(tmp_path, model.server_address[1])
        environ = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "OPENAI_API_KEY": "sk-fake"}
        door = Door()
        with Session.open(Home.at(root), environ=environ, cwd=tmp_path,
                          options=SessionOptions(bot_door=door)) as session:
            assert session.run_turn("hello").text == "Hi."
    finally:
        model.shutdown()
        model.server_close()
    body = json.loads(log.read_text().splitlines()[0])["body"]
    assert PROTOCOL_HEADING not in body["messages"][0]["content"]
    assert "message_agent" not in {t["function"]["name"] for t in body.get("tools", [])}
    assert door.sent == []
