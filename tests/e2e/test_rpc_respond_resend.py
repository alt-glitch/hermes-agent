"""An answer whose reply was lost (a page refreshed while `turn.respond` was in flight) can be sent again (harness 44):
`turn.respond` carries the client's id for the answer, and a resend of the answer that closed the prompt is told it
was taken, while another client's answer to the closed prompt is told how it had closed (answered by someone else,
expired, withdrawn). Before, every answer to a closed prompt read `accepted: false`, the same as losing the race.
`main`: an exact retry of a pending approval is replayed (fcff21c301). Through `python -m hermes.rpc --stdio` and
`tests/e2e/fake_provider.py`."""

from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared
ANSWER = {"kind": "clarify", "answers": {"q0": "red", "q1": "Warm."}}


def _ask(peer: Any, session: str) -> dict[str, Any]:
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": f"{session}-1", "text": "Pick a colour.", "create": {}})
    return peer.until("prompt.opened", timeout=60)["event"]["prompt"]


def test_a_resent_answer_is_told_it_was_taken_and_another_is_told_who_won(stdio: Any) -> None:
    peer, _log = stdio(conversation.CLARIFY_TURN)
    prompt = _ask(peer, "resend")
    first = peer.call("turn.respond", {"session": "resend", "prompt": prompt["id"], "answer": ANSWER,
                                       "request": "answer-1"})
    assert first["accepted"] is True and first.get("closed") is None
    assert peer.until("turn.finished", timeout=30)["event"]["outcome"] == "answered"
    again = peer.call("turn.respond", {"session": "resend", "prompt": prompt["id"], "answer": ANSWER,
                                       "request": "answer-1"})
    assert again["accepted"] is True and again.get("closed") is None
    other = peer.call("turn.respond", {"session": "resend", "prompt": prompt["id"], "answer": ANSWER,
                                       "request": "answer-2"})
    assert other["accepted"] is False and other["closed"] == "answered"
    anonymous = peer.call("turn.respond", {"session": "resend", "prompt": prompt["id"], "answer": ANSWER})
    assert anonymous["accepted"] is False and anonymous["closed"] == "answered"


def test_an_answer_to_an_expired_prompt_is_told_it_expired(stdio: Any) -> None:
    peer, log = stdio(conversation.CLARIFY_TURN)
    with (Path(log).parent / "home" / "config.yaml").open("a") as config:
        config.write("agent:\n  clarify_timeout: 3\n")
    prompt = _ask(peer, "late")
    closed = peer.until("prompt.closed", timeout=60)["event"]
    assert closed["outcome"] == "expired"
    late = peer.call("turn.respond", {"session": "late", "prompt": prompt["id"], "answer": ANSWER,
                                      "request": "answer-1"})
    assert late["accepted"] is False and late["closed"] == "expired"
    peer.until("turn.finished", timeout=30)
