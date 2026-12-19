"""The server keeps conversations open between turns as `main`'s gateway keeps its agents (`agent.agent_cache`,
gateway/run_agent_cache.py: at most `max_size` = 128, each let go after `idle_ttl_secs` = an hour idle), through
`python -m hermes.rpc --stdio` and `tests/e2e/fake_provider.py`. A memory plugin notes each close.

scale's report (19-12): the engine kept 8, so a messaging gateway with more than 8 chats in use re-read every chat's
whole history on each message (627 rows per turn at 16 chats) where main reads none; and the two config keys
were offered and never applied."""

from pathlib import Path
from typing import Any

import pytest
from tests.e2e import test_rpc_conversation as conversation
from tests.integration.test_plugin_memory import CONFIG, install
from tests.integration.waiting import until

pytestmark = pytest.mark.platforms("linux")
world, stdio = conversation.world, conversation.stdio  # the conversation tests' fixtures, shared

NOTED = '''
from hermes_plugin.memory import MemoryProvider


def open_notes(plugin):
    class Notes(MemoryProvider):
        name = "notebook"

        def shutdown(self):
            with open(plugin.data_dir / "closed", "a") as closed:
                closed.write("closed\\n")

    return Notes()
'''


def _home(world: Any, turns: int, cache: str = "") -> Path:
    home, _log = world([{"text": f"answer {n}"} for n in range(turns)])
    install(home, NOTED)
    with (home / "config.yaml").open("a") as config:
        config.write(CONFIG + cache)
    (home / "plugin-data/local-notes").mkdir(parents=True, exist_ok=True)
    return home


def _turn(peer: Any, session: str, request: str) -> None:
    peer.call("session.follow", {"session": session})
    since = len(peer.events)
    peer.call("turn.send", {"session": session, "request": request, "text": "Hello.", "create": {"source": "tui"}})
    peer.until("turn.finished", timeout=60, since=since)


def _closed(home: Path) -> int:
    closed = home / "plugin-data/local-notes/closed"
    return len(closed.read_text().splitlines()) if closed.exists() else 0


def test_twenty_conversations_stay_open_by_default(world: Any, stdio: Any) -> None:
    home = _home(world, 20)
    peer, _ = stdio(None)
    for n in range(20):
        _turn(peer, f"c-{n}", f"r-{n}")
    peer.call("ping", {})
    assert _closed(home) == 0          # the old bound (8) had closed twelve by now


def test_the_configured_bound_closes_the_least_recently_used(world: Any, stdio: Any) -> None:
    home = _home(world, 4, "agent:\n  agent_cache:\n    max_size: 2\n")
    peer, _ = stdio(None)
    for n in range(4):
        _turn(peer, f"c-{n}", f"r-{n}")
    until(lambda: _closed(home) == 2, timeout=30, why="the two oldest conversations were never closed")


def test_a_conversation_idle_past_the_configured_time_is_closed(world: Any, stdio: Any) -> None:
    home = _home(world, 40, "agent:\n  agent_cache:\n    idle_ttl_secs: 1\n")
    peer, _ = stdio(None)
    _turn(peer, "idle", "r-idle")
    turns = iter(range(39))
    # Another conversation's turns go on until the idle one's hour (a second here) has passed and a turn let it go.
    until(lambda: _turn(peer, "busy", f"b-{next(turns)}") or _closed(home) >= 1, timeout=60,
          why="the idle conversation was never closed")
