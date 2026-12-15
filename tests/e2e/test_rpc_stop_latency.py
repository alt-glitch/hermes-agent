"""A person's Stop reaches the model call and the command at once (harness invariant 23), through the real server
(`python -m hermes.rpc --stdio`) with `tests/e2e/fake_provider.py` as the model.

main polls for an interrupt every 0.3 s while a stream runs (agent/chat_completion_stream_monitor.py:276) and gives
a command that ignores TERM one second before KILL (terminal_backends/local.py `term_grace_s=1.0`). Measured on this
host (harness C-model.md, item 23): the provider saw the socket close 2-6 ms after `turn.interrupt` here (main 25-131
ms), and the next prompt's request arrived 0.11-0.26 s after the stop (main 0.37-0.61 s). The bounds below are a few
times those, so a loaded host passes and a stop that waits for the stream to end (ten seconds here) does not.
"""

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation
from tests.integration.waiting import until

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

SLOW = {"text": "word " * 50, "chunk_delay": 0.2}   # about ten seconds of streaming


def _turns(log: Path) -> int:
    """Turn requests the provider has received."""
    lines = log.read_text().splitlines() if log.exists() else []
    return sum(1 for line in lines if json.loads(line)["body"].get("tools"))


def test_a_stop_closes_the_model_stream_at_once_and_the_next_prompt_is_sent_at_once(stdio: Any) -> None:
    peer, log = stdio([SLOW, {"text": "Next answer."}])
    closed = log.with_name(log.name + ".closed")
    peer.call("session.follow", {"session": "fast-stop"})
    first = peer.call("turn.send", {"session": "fast-stop", "request": "a", "text": "talk", "create": {}})
    peer.until("text.delta")
    stopped_at = time.time()
    assert peer.call("turn.interrupt", {"session": "fast-stop", "turn": first["turn"]})["turn"] == first["turn"]
    finished = peer.until("turn.finished")["event"]
    assert finished["outcome"] == "interrupted" and finished["stopped_by"] == "user"
    until(closed.exists, timeout=5, interval=0.005)
    assert float(closed.read_text().split()[0]) - stopped_at < 4.0   # measured 2-6 ms; the stream runs ten seconds
    sent_at = time.monotonic()
    peer.call("turn.send", {"session": "fast-stop", "request": "b", "text": "and now?"})
    until(lambda: _turns(log) == 2, timeout=5, interval=0.005)
    assert time.monotonic() - sent_at < 2.0
    assert peer.until("turn.finished")["event"]["outcome"] == "answered"


def test_a_stop_ends_a_command_that_ignores_term_within_main_s_grace(stdio: Any, tmp_path: Path) -> None:
    marker = tmp_path / "started"
    command = f"trap '' TERM; touch {marker}; sleep 300"
    peer, _log = stdio([{"tool_calls": [{"name": "terminal", "arguments": {"command": command}}]},
                        {"text": "Stopped."}])
    peer.call("session.follow", {"session": "stop-cmd"})
    first = peer.call("turn.send", {"session": "stop-cmd", "request": "a", "text": "run it", "create": {}})
    until(marker.exists, timeout=30, interval=0.01)
    started = time.monotonic()
    peer.call("turn.interrupt", {"session": "stop-cmd", "turn": first["turn"]})
    assert peer.until("turn.finished")["event"]["outcome"] == "interrupted"
    [ended] = [e["event"] for e in peer.events if e["event"]["kind"] == "tool.finished"]
    assert ended["end"] == "interrupted"   # it returned because of the Stop (terminal W3's R9 case)
    until(lambda: not _sleepers(str(marker)), timeout=10, interval=0.01)
    assert time.monotonic() - started < 3.0   # one second of grace, then KILL (the grace: test_tools_exec_teardown)


def _sleepers(marker: str) -> list[int]:
    """Live processes whose command line names *marker* (the command's shell and its sleep)."""
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/stat", "rb") as stat:
                if stat.read().rsplit(b")", 1)[1].split()[0] in (b"Z", b"X"):
                    continue
            with open(f"/proc/{pid}/cmdline", "rb") as cmdline:
                if marker.encode() in cmdline.read():
                    found.append(int(pid))
        except (OSError, IndexError):
            continue
    return found
