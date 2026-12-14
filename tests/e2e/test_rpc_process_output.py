"""What a background process prints reaches a client live (`plans/product.md` §5; terminal request R2).

Through `python -m hermes.rpc --stdio`: a turn starts a process that prints lines over time (one holds a secret);
the client following the session receives `process.output` chunks placed by character offset, in whole lines,
redacted, ending with one `done` chunk; `processes.follow` reads the same text from any offset. Before this a
running process's output reached a client only at its end (`process.changed` at start and end), so a panel
showed nothing for a running server.
"""

import json
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

SECRET = "sk-ant-api03-" + "Zq7xK2mP9vR4tL8wN3jH6yB1cF5dG0sA" * 2 + "-AA"
SCRIPT = ("for i in 1 2 3; do echo line-$i; sleep 0.2; done; "
          f"echo token={SECRET}; printf 'partial-'; sleep 0.3; echo end; sleep 60")
PRINTER = [{"tool_calls": [{"name": "terminal", "arguments": {"command": SCRIPT, "background": True}}]},
           {"text": "It prints."}]


def _chunks(peer: Any) -> list[dict[str, Any]]:
    return [e["event"]["chunk"] for e in peer.events if e["event"]["kind"] == "process.output"]


def test_a_running_process_prints_to_a_following_client_in_whole_redacted_lines(stdio: Any) -> None:
    peer, _log = stdio(PRINTER)
    peer.call("session.follow", {"session": "chat-1"})
    peer.call("turn.send", {"session": "chat-1", "request": "req-1", "text": "Print lines.",
                            "create": {"source": "tui"}})
    peer.until("turn.finished")
    process = next(e["event"]["process"]["id"] for e in peer.events if e["event"]["kind"] == "process.changed")

    peer.pump(lambda: "end\n" in "".join(c["text"] for c in _chunks(peer)))
    chunks = _chunks(peer)
    assert all(c["process"] == process for c in chunks)
    assert [c["offset"] for c in chunks[1:]] == [c["next"] for c in chunks[:-1]]   # contiguous by offset
    assert all(c["text"].endswith("\n") and not c["gap"] and not c["done"] for c in chunks)   # whole lines
    text = "".join(c["text"] for c in chunks)
    assert text.startswith("line-1\nline-2\nline-3\n") and "partial-end\n" in text
    assert SECRET not in text and "token=" in text   # redacted, the line kept

    whole = peer.call("processes.follow", {"session": "chat-1", "process": process})
    assert whole["offset"] == 0 and whole["text"] == text and whole["next"] == chunks[-1]["next"]
    tail = peer.call("processes.follow", {"session": "chat-1", "process": process, "after": chunks[1]["offset"]})
    assert tail["offset"] == chunks[1]["offset"] and tail["text"] == "".join(c["text"] for c in chunks[1:])

    peer.call("processes.stop", {"session": "chat-1", "process": process})
    peer.pump(lambda: any(c["done"] for c in _chunks(peer)))
    assert [c["done"] for c in _chunks(peer)].count(True) == 1 and _chunks(peer)[-1]["done"]
    missing = peer.request("processes.follow", {"session": "chat-1", "process": "proc_000000000000"})
    peer.pump(lambda: missing in peer.replies)
    assert peer.replies[missing]["error"]["data"]["kind"] == "not_found"
    shown = [e for e in peer.events if e["event"]["kind"] in ("process.output", "process.changed")]
    assert SECRET not in json.dumps(shown)   # the model's own call names it; what the process printed is redacted
