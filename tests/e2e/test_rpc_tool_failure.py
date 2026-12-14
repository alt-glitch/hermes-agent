"""A tool that returns a result saying it failed ends its call `failed` (terminal request R9), live and stored,
through the real server (`python -m hermes.rpc --stdio`) and the real tools, with `tests/e2e/fake_provider.py` as
the model. `main` draws these calls with its failure mark (`agent/display._detect_tool_failure`)."""

from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared


def _call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"tool_calls": [{"name": name, "arguments": arguments}]}


def test_a_result_that_says_it_failed_ends_failed_live_and_on_a_fresh_server(stdio: Any) -> None:
    steps = [_call("read_file", path="no-such-file.txt"), _call("terminal", command="exit 3"),
             _call("delegate_task", tasks=[{"goal": f"Count the lines of file number {n} in the repository"}
                                             for n in range(11)]),
             _call("terminal", command="echo fine"), {"text": "Three failed, one ran."}]
    peer, _log = stdio(steps)
    peer.call("session.follow", {"session": "r9"})
    peer.call("turn.send", {"session": "r9", "request": "r9-1", "text": "Try things.", "create": {"source": "tui"}})
    assert peer.until("turn.finished", timeout=60)["event"]["outcome"] == "answered"
    finished = [e["event"] for e in peer.events if e["event"]["kind"] == "tool.finished"]
    assert [(e["end"], e["is_error"]) for e in finished] == [("failed", True)] * 3 + [("succeeded", False)]
    fresh, _ = stdio([])
    history = fresh.call("sessions.messages", {"session": "r9"})["messages"]
    stored = [m["parts"][0] for m in history if m["role"] == "tool"]
    assert [(p["end"], p["is_error"], p["ending"]["end"]) for p in stored] == \
        [("failed", True, "failed")] * 3 + [("succeeded", False, "succeeded")]
    assert "Too many tasks" in stored[2]["content"]
