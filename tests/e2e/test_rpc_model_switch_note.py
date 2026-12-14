"""After `/model` moves a conversation to another model (the terminal UI and desktop plan with `models.plan` and apply
with `sessions.update{model}`), the model is told at the next message, in `main`'s words, and only there: `main`
prepends "[Note: model was just switched from A to B via P. Adjust your self-identification accordingly.]" to the
next user message's model input (hermes_cli/cli_model_switch_mixin.py:177, gateway/slash_commands_model.py:244)
and the person's stored message stays their own words; main also rebuilds the system prompt for the new model
(agent/agent_runtime_helpers.py: `_cached_system_prompt = None` at the switch). Through
`python -m hermes.rpc --stdio` and `tests/e2e/fake_provider.py`."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared
NOTE = "[Note: model was just switched from fake-model to other-model via "


def _last_user(body: dict[str, Any]) -> str:
    content = [m for m in body["messages"] if m["role"] == "user"][-1]["content"]
    return content if isinstance(content, str) else "".join(p.get("text", "") for p in content)


def _turn(peer: Any, request: str, text: str) -> None:
    peer.call("turn.send", {"session": "switch", "request": request, "text": text, "create": {"source": "tui"}})
    assert peer.until("turn.finished", timeout=60, since=len(peer.events))["event"]["outcome"] == "answered"


def test_the_next_message_after_a_switch_tells_the_model_and_only_that_one(stdio: Any) -> None:
    peer, log = stdio([{"text": "first"}, {"text": "second"}, {"text": "third"}])
    peer.call("session.follow", {"session": "switch"})
    _turn(peer, "r1", "One.")
    peer.call("sessions.update", {"session": "switch", "model": {"provider": "custom", "model": "other-model"}})
    _turn(peer, "r2", "Two.")
    _turn(peer, "r3", "Three.")
    bodies = [b for b in (json.loads(line)["body"] for line in Path(log).read_text().splitlines()) if b.get("tools")]
    assert [b["model"] for b in bodies] == ["fake-model", "other-model", "other-model"]
    assert NOTE not in _last_user(bodies[0])
    told = _last_user(bodies[1])
    assert NOTE in told and told.endswith("Two.")
    assert "Adjust your self-identification accordingly.]" in told
    assert NOTE not in _last_user(bodies[2])
    # The prompt is rebuilt for the new model once, at the switch (main drops its cached prompt), then held again.
    systems = [b["messages"][0]["content"] for b in bodies]
    assert "fake-model" in systems[0] and "other-model" not in systems[0]
    assert "other-model" in systems[1] and systems[2] == systems[1]
    assert bodies[2]["messages"][:len(bodies[1]["messages"])] == bodies[1]["messages"]   # the new prefix holds
    stored = [m for m in peer.call("sessions.messages", {"session": "switch"})["messages"] if m["role"] == "user"]
    assert [json.dumps(m["parts"]) for m in stored if NOTE in json.dumps(m["parts"])] == []
