"""A turn's guidance (a spoken turn's transcript and answer contract on desktop) rides on the model's copy of that
one message, never in the system prompt, so the cached prefix holds across voice and typed turns (harness 14b;
`main`'s desktop voice `_prepend_note`, tui_gateway/session_notifications). Through `python -m hermes.rpc --stdio`
and `tests/e2e/fake_provider.py`."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared
GUIDANCE = "Voice input. Answer in two short spoken sentences."


def _turn(peer: Any, request: str, text: str, **extra: Any) -> None:
    peer.call("turn.send", {"session": "voice", "request": request, "text": text, "create": {"source": "desktop"},
                            **extra})
    assert peer.until("turn.finished", timeout=60, since=len(peer.events))["event"]["outcome"] == "answered"


def test_guidance_rides_on_its_message_and_the_prefix_holds(stdio: Any) -> None:
    peer, log = stdio([{"text": "typed answer"}, {"text": "spoken answer"}, {"text": "typed again"}])
    peer.call("session.follow", {"session": "voice"})
    _turn(peer, "v1", "First, typed.")
    _turn(peer, "v2", "Second, spoken.", guidance=GUIDANCE)
    _turn(peer, "v3", "Third, typed.")
    bodies = [b for b in (json.loads(line)["body"] for line in Path(log).read_text().splitlines()) if b.get("tools")]
    assert len(bodies) == 3
    assert bodies[0]["messages"][0] == bodies[1]["messages"][0] == bodies[2]["messages"][0]   # one system message
    assert GUIDANCE not in json.dumps(bodies[0]["messages"][0])
    spoken = json.dumps(bodies[1]["messages"][-1]["content"])
    assert GUIDANCE in spoken and "Second, spoken." in spoken
    assert bodies[2]["messages"][:len(bodies[1]["messages"])] == bodies[1]["messages"]   # each request extends the last
    stored = [m for m in peer.call("sessions.messages", {"session": "voice"})["messages"] if m["role"] == "user"]
    assert not any(GUIDANCE in json.dumps(m["parts"]) for m in stored)
