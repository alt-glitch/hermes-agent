"""A slow close of a conversation the server lets go never holds back another conversation's turn (harness 36 gap 3).
The server keeps idle conversations open (`agent.agent_cache.max_size`, 8 here) and closes the least recently used
when a turn ends; that close runs on the server's closer, so the turn whose end let it go still finishes at once,
and the close ends by itself later. A memory plugin whose shutdown waits on a FIFO the test opens stands for a slow
close (a provider's last flush, an MCP server slow to exit). Through `python -m hermes.rpc --stdio` and
`tests/e2e/fake_provider.py`."""

import errno
import os
from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation
from tests.integration.test_plugin_memory import CONFIG, install
from tests.integration.waiting import until

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared
KEEP_OPEN = 8
CACHE = f"agent:\n  agent_cache:\n    max_size: {KEEP_OPEN}\n"   # main's key: how many idle conversations stay open

SLOW = '''
import os

from hermes_plugin.memory import MemoryProvider


def open_notes(plugin):
    class Notes(MemoryProvider):
        name = "notebook"

        def shutdown(self):
            data = plugin.data_dir
            try:
                os.rename(data / "hold", data / "held")   # the first close only waits
            except FileNotFoundError:
                return
            with open(data / "gate") as gate:            # a FIFO: blocks until the test opens it to write
                gate.read()
            (data / "closed").write_text("closed")

    return Notes()
'''


def _release(gate: Path) -> bool:
    """Open the FIFO to write and close it: its reader sees the end. False when nobody reads it yet."""
    try:
        os.close(os.open(gate, os.O_WRONLY | os.O_NONBLOCK))
    except OSError as error:
        if error.errno == errno.ENXIO:
            return False
        raise
    return True


def test_a_slow_close_of_a_conversation_let_go_does_not_hold_the_turn_that_let_it_go(world: Any, stdio: Any) -> None:
    count = KEEP_OPEN + 1
    home, _log = world([{"text": f"answer {n}"} for n in range(count)])
    install(home, SLOW)
    with (home / "config.yaml").open("a") as config:   # a plugin call may take ten minutes before it is given up
        config.write(CONFIG.replace("plugins:\n", "plugins:\n  hook_callback_timeout: 600\n", 1) + CACHE)
    data = home / "plugin-data/local-notes"
    data.mkdir(parents=True, exist_ok=True)
    (data / "hold").touch()
    os.mkfifo(data / "gate")
    peer, _ = stdio(None)
    try:
        for n in range(count):   # the last turn's end lets the first conversation go
            peer.call("session.follow", {"session": f"c-{n}"})
            since = len(peer.events)
            peer.call("turn.send", {"session": f"c-{n}", "request": f"r-{n}", "text": "Hello.",
                                    "create": {"source": "tui"}})
            peer.until("turn.finished", timeout=60, since=since)
        until(lambda: (data / "held").exists(), timeout=30, why="the first conversation was never closed")
        assert not (data / "closed").exists(), "the slow close ended before the gate opened"
    finally:
        until(lambda: _release(data / "gate") or not (data / "held").exists(), timeout=30,
              why="nobody reads the gate")
    until(lambda: (data / "closed").exists(), timeout=30, why="the close never finished")
