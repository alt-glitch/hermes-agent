"""A provider that names every tool call `call_0` (llama.cpp; main 0b8fd04bea), or sends none, still gets every
call run and every result back (harness invariants 4 and 8), through the real server (`python -m hermes.rpc
--stdio`) with `tests/e2e/fake_provider.py` as the model. Before: the reply was refused with `IllegalAppend` and
the turn died."""

import json
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _echo(call_id: str, word: str) -> dict[str, Any]:
    return {"id": call_id, "name": "terminal", "arguments": {"command": f"echo {word}"}}


def test_reused_and_blank_call_ids_run_every_call_and_pair_every_result(stdio: Any) -> None:
    steps = [{"tool_calls": [_echo("call_0", "one"), _echo("call_0", "two")]},
             {"tool_calls": [_echo("call_0", "three"), _echo("", "four"), _echo("", "four")]},
             {"text": "All four ran."}]
    peer, log = stdio(steps)
    peer.call("session.follow", {"session": "ids"})
    peer.call("turn.send", {"session": "ids", "request": "ids-1", "text": "Echo things.", "create": {"source": "tui"}})
    finished = peer.until("turn.finished", timeout=60)["event"]
    assert finished["outcome"] == "answered" and finished["failure"] is None
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    last = [body for body in bodies if body.get("tools")][-1]["messages"]   # the turn's last request
    calls = [call["id"] for m in last if m["role"] == "assistant" for call in m.get("tool_calls") or ()]
    results = {m["tool_call_id"]: json.loads(m["content"])["output"].strip() for m in last if m["role"] == "tool"}
    assert len(calls) == len(set(calls)) == 5 and calls[:3] == ["call_0", "call_0_d2", "call_0_d3"]
    assert [results[c] for c in calls] == ["one", "two", "three", "four", "four"]
    tools = [e["event"] for e in peer.events if e["event"]["kind"] == "tool.finished"]
    assert [t["end"] for t in tools] == ["succeeded"] * 5 and len({t["call"] for t in tools}) == 5
