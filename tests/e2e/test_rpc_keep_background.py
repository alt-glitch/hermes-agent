"""Opening many conversations never stops another one's background work (harness 36 gap 3). The server keeps a
few idle conversations open (`KEEP_OPEN`) and closes the least recently used; closing one stops what its tools
left running. A conversation whose background process still runs is therefore never the one closed. Through
`python -m hermes.rpc --stdio` and `tests/e2e/fake_provider.py`. (main keeps a gateway agent with running background
work alive the same way: its processes are owned by the gateway, not by a cached agent.)"""

from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation

from hermes.rpc.live.engine import KEEP_OPEN

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

SLEEPER = [{"tool_calls": [{"name": "terminal", "arguments": {"command": "sleep 900", "background": True}}]},
           {"text": "It runs in the background."}]


def test_a_conversation_with_a_running_process_outlasts_many_newer_ones(stdio: Any) -> None:
    others = KEEP_OPEN + 2
    peer, _log = stdio(SLEEPER + [{"text": f"answer {n}"} for n in range(others)])
    peer.call("session.follow", {"session": "bg"})
    peer.call("turn.send", {"session": "bg", "request": "bg-1", "text": "Start it.", "create": {"source": "tui"}})
    peer.pump(lambda: any(e["event"]["kind"] == "turn.finished" for e in peer.events), timeout=60)
    for n in range(others):
        peer.call("session.follow", {"session": f"other-{n}"})
        peer.call("turn.send", {"session": f"other-{n}", "request": f"o-{n}", "text": "Hello.",
                                "create": {"source": "tui"}})
        peer.until("turn.finished", timeout=60)
    listed = peer.call("processes.list", {"session": "bg"})["processes"]
    assert [p["state"]["kind"] for p in listed] == ["running"], listed
    peer.call("processes.stop", {"session": "bg", "process": listed[0]["id"]})
