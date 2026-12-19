"""A clarify prompt remembers the questions already answered (harness 45): `turn.lock_answer` answers one question
at a time (`main`'s clarify.lock), every client sees it (`prompt.progress`, and `ClarifyPrompt.locked` in the state a
new follower gets), the last lock closes the prompt answered, and when the prompt closes any other way (it expires,
the turn is stopped) the answers given stand and the model reads them with the outcome (`main`'s
approval/clarify_batch.py `settle_batch`: "the locked answers stand"). Before, a stop or an expiry lost every partial
answer. Through `python -m hermes.rpc --stdio` and `tests/e2e/fake_provider.py`."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _clarify_result(log: Path) -> dict[str, Any]:
    bodies = [json.loads(line)["body"] for line in Path(log).read_text().splitlines()]
    tool = [m for m in [b for b in bodies if b.get("tools")][-1]["messages"] if m["role"] == "tool"][-1]
    return json.loads(tool["content"])


def _ask(peer: Any, session: str) -> dict[str, Any]:
    peer.call("session.follow", {"session": session})
    peer.call("turn.send", {"session": session, "request": f"{session}-1", "text": "Pick a colour.", "create": {}})
    return peer.until("prompt.opened", timeout=60)["event"]["prompt"]


def test_locking_every_question_answers_the_prompt(stdio: Any) -> None:
    peer, log = stdio(conversation.CLARIFY_TURN)
    prompt = _ask(peer, "all")
    since = len(peer.events)
    first = peer.call("turn.lock_answer", {"session": "all", "prompt": prompt["id"], "question": "q0",
                                           "answer": "red"})
    assert first == {"accepted": True, "closed": False}
    progress = peer.until("prompt.progress", timeout=10, since=since)["event"]
    assert (progress["prompt"], progress["question"], progress["answer"]) == (prompt["id"], "q0", "red")
    last = peer.call("turn.lock_answer", {"session": "all", "prompt": prompt["id"], "question": "q1",
                                          "answer": "It is warm."})
    assert last == {"accepted": True, "closed": True}
    assert peer.until("turn.finished", timeout=30)["event"]["outcome"] == "answered"
    closed = [e["event"] for e in peer.events if e["event"]["kind"] == "prompt.closed"]
    assert [(c["prompt"], c["outcome"]) for c in closed] == [(prompt["id"], "answered")]
    result = _clarify_result(log)
    assert result["outcome"] == "submitted"
    assert [(r["status"], r["user_response"]) for r in result["responses"]] == [
        ("answered", "red"), ("answered", "It is warm.")]


def test_an_answer_given_stands_when_the_prompt_expires_and_a_new_follower_sees_it(stdio: Any) -> None:
    peer, log = stdio(conversation.CLARIFY_TURN)
    with (Path(log).parent / "home" / "config.yaml").open("a") as config:
        config.write("agent:\n  clarify_timeout: 5\n")
    prompt = _ask(peer, "part")
    peer.call("turn.lock_answer", {"session": "part", "prompt": prompt["id"], "question": "q0", "answer": "blue"})
    peer.call("session.unfollow", {"session": "part"})   # a refreshed page follows the conversation again
    since = len(peer.events)
    peer.call("session.follow", {"session": "part"})
    state = next(e["event"]["state"] for e in peer.events[since:] if e["event"]["kind"] == "reset")
    assert [(p["id"], p["locked"]) for p in state["prompts"]] == [(prompt["id"], {"q0": "blue"})]
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    result = _clarify_result(log)
    assert result["outcome"] == "timed_out"
    assert [(r["status"], r["user_response"]) for r in result["responses"]] == [("answered", "blue"),
                                                                              ("unanswered", None)]


def test_a_whole_answer_is_laid_over_the_locked_ones(stdio: Any) -> None:
    peer, log = stdio(conversation.CLARIFY_TURN)
    prompt = _ask(peer, "over")
    peer.call("turn.lock_answer", {"session": "over", "prompt": prompt["id"], "question": "q1", "answer": "Calm."})
    peer.call("turn.respond", {"session": "over", "prompt": prompt["id"],
                               "answer": {"kind": "clarify", "answers": {"q0": "red"}}})
    assert peer.until("turn.finished", timeout=30)["event"]["outcome"] == "answered"
    assert [(r["status"], r["user_response"]) for r in _clarify_result(log)["responses"]] == [
        ("answered", "red"), ("answered", "Calm.")]


def test_a_question_the_prompt_does_not_ask_is_refused(stdio: Any) -> None:
    peer, _log = stdio(conversation.CLARIFY_TURN)
    prompt = _ask(peer, "bad")
    with pytest.raises(Exception, match="no question"):
        peer.call("turn.lock_answer", {"session": "bad", "prompt": prompt["id"], "question": "q9", "answer": "x"})
    peer.call("turn.respond", {"session": "bad", "prompt": prompt["id"],
                               "answer": {"kind": "clarify", "answers": {"q0": "red", "q1": "ok"}}})
    peer.until("turn.finished", timeout=30)
