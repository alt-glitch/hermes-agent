"""The tool-call loop guard in a real turn (`python -m hermes.rpc --stdio`, the real tools, `tests/e2e/fake_provider.py`
as the model): what the model is sent back for a call it keeps repeating, and the turn a guard halt ends, as
`main`'s guardrails do (`agent/tool_guardrails.py`; the decisions themselves are compared with `main`'s in
tests/differential/test_agent_loop_guard_vs_main.py)."""

import json
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


def _tool_results(log: Path) -> list[str]:
    """The tool results the model was sent, in order, as the last request carries them."""
    bodies = [json.loads(line)["body"] for line in log.read_text().splitlines()]
    last = [b for b in bodies if b.get("tools")][-1]
    return [m["content"] if isinstance(m["content"], str) else "".join(p.get("text", "") for p in m["content"])
            for m in last["messages"] if m["role"] == "tool"]


def test_a_repeated_failing_call_is_warned_then_refused_and_the_turn_goes_on(stdio: Any) -> None:
    peer, log = stdio([_call("read_file", path="no-such-file.txt")] * 7 + [{"text": "I give up on that file."}])
    peer.call("session.follow", {"session": "loop"})
    peer.call("turn.send", {"session": "loop", "request": "loop-1", "text": "Read it.", "create": {"source": "tui"}})
    finished = peer.until("turn.finished", timeout=90)["event"]
    assert finished["outcome"] == "answered"
    results = _tool_results(log)
    assert len(results) == 7
    assert "Tool loop" not in results[0]
    for count in (2, 3, 4, 5):   # it ran, failed the same way, and the model is told so
        assert f"[Tool loop warning: repeated_exact_failure_warning; count={count};" in results[count - 1]
        assert "File not found" in results[count - 1] or "not found" in results[count - 1].lower()
    for count in (6, 7):         # past hard_stop_after (5): not run again, answered with a steer
        refusal = json.loads(results[count - 1])
        assert refusal["guardrail_refusal"] is True
        assert refusal["error"].startswith(f"[Tool loop steer: repeated_exact_failure_steer; count={count}; Not run "
                                           f"again: this is attempt {count} of the exact same read_file call")
    ends = [e["event"]["end"] for e in peer.events if e["event"]["kind"] == "tool.finished"]
    assert ends == ["failed"] * 5 + ["succeeded"] * 2   # a steer is a harness refusal, not a failure


def test_one_tool_failing_past_its_limit_ends_the_turn_where_hard_stops_are_on(stdio: Any) -> None:
    paths = [f"missing-{n}.txt" for n in range(9)]
    peer, log = stdio([_call("read_file", path=p) for p in paths] + [{"text": "never asked"}])
    home = Path(log).parent / "home"
    with (home / "config.yaml").open("a") as config:
        config.write("tool_loop_guardrails:\n  hard_stop_enabled: true\n")
    peer.call("session.follow", {"session": "halt"})
    peer.call("turn.send", {"session": "halt", "request": "halt-1", "text": "Read them.",
                            "create": {"source": "tui"}})
    finished = peer.until("turn.finished", timeout=90)["event"]
    assert finished["outcome"] == "answered"
    results = _tool_results(log)
    assert len(results) == 7   # the 8th distinct failure halts the turn after its round: no request carries it
    assert "[Tool loop warning: same_tool_failure_warning; count=3; read_file has failed 3 times" in results[2]
    shown = "".join(e["event"].get("text", "") for e in peer.events if e["event"]["kind"] == "text.delta")
    assert ("I stopped retrying because I kept running read_file 8 times without making progress." in shown)
    history = peer.call("sessions.messages", {"session": "halt"})["messages"]
    assert history[-1]["role"] == "assistant"
    assert "I stopped retrying because I kept running read_file 8 times" in json.dumps(history[-1])
