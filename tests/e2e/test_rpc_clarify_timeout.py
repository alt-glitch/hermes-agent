"""An unanswered question does not hold the turn (and the conversation) forever (harness 36): every surface waits
`agent.clarify_timeout` seconds (90 by default, `clarify.timeout` if set, <= 0 no limit), then the card expires and
the model reads `outcome: timed_out` (main approval/clarify_gateway.py:281 `resolve_clarify_timeout`; the terminal
UI and desktop bridge tui_gateway/server.py:964, chats gateway/session_clarify_batch.py:27). Through
`python -m hermes.rpc --stdio` and `tests/e2e/fake_provider.py`."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def test_a_question_nobody_answers_expires_and_the_turn_goes_on(stdio: Any) -> None:
    peer, log = stdio(conversation.CLARIFY_TURN)
    with (Path(log).parent / "home" / "config.yaml").open("a") as config:
        config.write("agent:\n  clarify_timeout: 1\n")
    peer.call("session.follow", {"session": "late"})
    peer.call("turn.send", {"session": "late", "request": "l-1", "text": "Pick a colour.", "create": {}})
    prompt = peer.until("prompt.opened", timeout=60)["event"]["prompt"]
    assert prompt["kind"] == "clarify" and prompt["expires_at"] is not None
    assert peer.until("turn.finished", timeout=30)["event"]["outcome"] == "answered"
    closed = [e["event"] for e in peer.events if e["event"]["kind"] == "prompt.closed"]
    assert [(c["prompt"], c["outcome"]) for c in closed] == [(prompt["id"], "expired")]
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    result = [m for m in [b for b in bodies if b.get("tools")][-1]["messages"] if m["role"] == "tool"][-1]
    assert json.loads(result["content"])["outcome"] == "timed_out"
