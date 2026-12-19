"""`/reload mcp` on an open conversation (`Session.reload_mcp`), with real stdio MCP servers (`mcp_servers/server.py`)
and the scripted provider: the servers connect again from config.yaml as saved now, the answer names what was
reconnected, added, removed and what did not connect, and the next turn's tools[] come from the servers live now
(main: gateway/run_turn.py `_execute_mcp_reload`, cli_info_mixin `_reload_mcp`). The note the model gets is main's
`format_mcp_reconcile_notice` words, compared with main's own function."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from tests.differential import oneshot
from tests.integration.test_agent_session import bodies, provider
from tests.integration.test_tools_mcp import stdio_entry

from hermes.agent import Session
from hermes.agent.notices import mcp_reconciled

pytestmark = pytest.mark.platforms("linux")

CHECKOUT = Path("/home/dev/workspaces/_refs/hermes-baseline")


def _bridge(body: dict[str, Any]) -> str:
    """The deferred tools' bridge description the request carries (it names each MCP server and its tools)."""
    return next(t["function"]["description"] for t in body["tools"] if t["function"]["name"] == "tool_search")


def _servers(home: Path, entries: str) -> None:
    config = home / "config.yaml"
    head = config.read_text().split("mcp_servers:\n")[0]
    config.write_text(head + ("mcp_servers:\n" + entries if entries else ""))


def test_reload_connects_what_config_names_now_and_the_next_turn_offers_it(tmp_path: Path) -> None:
    steps = [{"text": "one"}, {"text": "two"}]
    with provider(tmp_path, steps, "mcp_servers:\n" + stdio_entry("alpha")) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path / "work") as session:
            session.run_turn("hello")
            _servers(home.path, stdio_entry("alpha") + stdio_entry("beta")
                     + "  gamma:\n    command: /nonexistent/mcp-server\n")
            reloaded = session.reload_mcp()
            session.run_turn("again")
        first, second = bodies(log)[-2:]
    assert reloaded is not None
    assert (reloaded.reconnected, reloaded.added, reloaded.removed, reloaded.failed) == (
        ("alpha",), ("beta",), (), ("gamma",))
    assert reloaded.tools == 20   # each server's `tools` mode offers ten
    assert "alpha tools (" in _bridge(first) and "beta tools (" not in _bridge(first)
    assert "alpha tools (" in _bridge(second) and "beta tools (" in _bridge(second)


def test_reload_on_a_conversation_opened_without_servers_reaches_one_added_since(tmp_path: Path) -> None:
    with provider(tmp_path, [{"text": "one"}, {"text": "two"}]) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path / "work") as session:
            session.run_turn("hello")
            assert session.reload_mcp() is None   # nothing names a server yet
            _servers(home.path, stdio_entry("beta"))
            reloaded = session.reload_mcp()
            session.run_turn("again")
        second = bodies(log)[-1]
    assert reloaded is not None and reloaded.added == ("beta",) and not reloaded.failed
    assert "beta tools (" in _bridge(second)


def test_a_removed_server_is_gone_from_the_answer_and_the_next_turn(tmp_path: Path) -> None:
    steps = [{"text": "one"}, {"text": "two"}]
    with provider(tmp_path, steps, "mcp_servers:\n" + stdio_entry("alpha")) as (home, environ, log):
        with Session.open(home, environ=environ, cwd=tmp_path / "work") as session:
            session.run_turn("hello")
            _servers(home.path, stdio_entry("beta"))
            reloaded = session.reload_mcp()
            session.run_turn("again")
        second = bodies(log)[-1]
    assert reloaded is not None and (reloaded.added, reloaded.removed) == (("beta",), ("alpha",))
    assert "alpha tools (" not in _bridge(second) and "beta tools (" in _bridge(second)


CASES = [((), (), (), 0), (("b",), (), (), 3), (("z", "a"), ("m",), ("q",), 1), ((), ("s1", "s2"), (), 12),
         ((), (), ("gone",), 0)]


@pytest.mark.skipif(not oneshot.available(), reason="main's tree is not on this machine")
def test_the_note_is_mains_reconcile_words(tmp_path: Path) -> None:
    script = tmp_path / "notes.py"
    script.write_text(
        "import json, sys\nsys.path.insert(0, sys.argv[1])\n"
        "from tools.mcp.schema import format_mcp_reconcile_notice as f\n"
        "print(json.dumps([f(added=list(a), restarted=list(r), removed=list(d), tool_count=n)"
        " for a, r, d, n in json.loads(sys.argv[2])]))\n")
    done = subprocess.run([str(oneshot.BSH), str(oneshot.MAIN_BIN.parent / "python"), str(script), str(CHECKOUT),
                           json.dumps(CASES)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    theirs = json.loads(done.stdout.strip().splitlines()[-1])
    ours = [mcp_reconciled(a, r, d, n).body for a, r, d, n in CASES]
    assert [f"<system-reminder>\n{body}\n</system-reminder>" for body in ours] == theirs
