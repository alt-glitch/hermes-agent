"""`/stop` from the terminal UI through the real server while a turn runs: main's order (`interrupt_then_dispatch`
on its `/stop` row, then `_stop_background_work`): the running turn is stopped, then the background process the
conversation started, and the answer says so in main's words. Between turns it is
tests/differential/test_slash_terminal_vs_main.py::test_stop_ends_the_conversations_background_processes_...
"""

import threading
from pathlib import Path
from typing import Any

from tests.e2e import test_rpc_conversation as conversation

world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

SLEEPER = "sleep 3127"   # a command line no other test runs


def _sleepers() -> list[int]:
    """Live processes running SLEEPER (a zombie has ended)."""
    found = []
    for proc in Path("/proc").iterdir():
        try:
            if proc.name.isdigit() and (proc / "cmdline").read_bytes().split(b"\0")[:2] == SLEEPER.encode().split() \
                    and (proc / "stat").read_text().rsplit(")", 1)[1].split()[0] not in ("Z", "X"):
                found.append(int(proc.name))
        except OSError:
            continue
    return found


def test_stop_during_a_turn_stops_the_turn_then_its_background_process(stdio: Any) -> None:
    held = threading.Event()   # the model's second answer waits until the test ends
    try:
        start = {"name": "terminal", "arguments": {"command": SLEEPER, "background": True}}
        peer, _log = stdio([{"tool_calls": [start]}, {"text": "Still thinking.", "until": held}])
        peer.call("session.follow", {"session": "busy"})
        peer.call("turn.send", {"session": "busy", "request": "s-1", "text": "start it", "create": {"source": "tui"}})
        assert peer.until("tool.finished", since=0)["event"]["end"] == "succeeded"
        assert len(_sleepers()) == 1
        reply = peer.call("commands.run", {"session": "busy", "request": "s-2", "line": "/stop"})
        assert reply["output"] == ("  ⚡ Interrupting agent...\n  Stopping 1 background process(es)...\n"
                                   "  ✅ Stopped 1 process(es).")
        assert peer.until("turn.finished", since=0)["event"]["outcome"] == "interrupted"
        assert _sleepers() == []
        again = peer.call("commands.run", {"session": "busy", "request": "s-3", "line": "/stop"})
        assert again["output"] == "  No running background processes."
    finally:
        held.set()
