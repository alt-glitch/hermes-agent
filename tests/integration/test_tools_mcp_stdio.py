"""A real stdio MCP server on the installed SDK: connect, list its tools, call one, lose the server
mid-session and get it back, and never replay a call the server may have run. Plus the import
contract: nothing that builds tools[] or answers ``hermes --help`` loads the MCP SDK."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.tools.mcp.fixtures import reset_mcp_state, stdio_server_config
from tests.waiting import wait_until
from tools.mcp.manager import discover_mcp_tools, get_mcp_status
from tools.registry import registry

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


def _call(name: str, args: dict | None = None) -> dict:
    raw = registry.dispatch(name, args or {})
    return raw if isinstance(raw, dict) else json.loads(raw)


def _pid_answer() -> str | None:
    try:
        value = _call("mcp__local__pid").get("result")
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, str) and value.isdigit() else None


@pytest.mark.platforms("posix")
def test_stdio_server_connects_serves_and_comes_back_after_exiting(hermes_home, tmp_path: Path) -> None:
    ledger, boots = tmp_path / "mutations.json", tmp_path / "boots.log"
    hermes_home.write_config({"mcp_servers": {"local": stdio_server_config(
        env={"FAKE_MCP_LEDGER_PATH": str(ledger), "FAKE_MCP_BOOT_LOG": str(boots)}, extra={"trust": "full"})}})

    tools = discover_mcp_tools()
    assert {"mcp__local__echo", "mcp__local__pid", "mcp__local__mutate"} <= set(tools)
    assert get_mcp_status()[0]["status"] == "connected"
    assert _call("mcp__local__echo", {"text": "hello"})["result"] == "hello"

    first = _pid_answer()
    assert first is not None
    os.kill(int(first), signal.SIGKILL)   # the server process dies between calls
    wait_until(lambda: (pid := _pid_answer()) is not None and pid != first, timeout=20.0,
               what="a new server process answering after the old one died")
    assert _call("mcp__local__echo", {"text": "back"})["result"] == "back"

    assert _call("mcp__local__mutate", {"value": "once"}).get("result") is not None
    crashed = _call("mcp__local__crash_now")          # the server exits while running the call
    assert crashed.get("outcome_uncertain") is True, crashed
    assert "did not replay" in crashed["error"]
    wait_until(lambda: _pid_answer() is not None, timeout=20.0, what="the server back after a mid-call exit")
    assert json.loads(ledger.read_text(encoding="utf-8")) == ["once"]
    # first boot, the respawn after the kill, the respawn after the crash: a replayed crash_now would add one
    assert len(boots.read_text(encoding="utf-8").split()) == 3


_IMPORT_PROBE = textwrap.dedent("""
    import atexit, os, sys
    from pathlib import Path
    home = Path(os.environ["HERMES_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text(
        "mcp_servers:\\n  local:\\n    command: /bin/true\\n  remote:\\n    url: https://example.invalid/mcp\\n")
    heavy = ("mcp", "fastapi", "uvicorn")
    atexit.register(lambda: sys.__stdout__.write("LOADED=" + ",".join(m for m in heavy if m in sys.modules) + "\\n"))
    if sys.argv[1] == "build":
        import tools.mcp
        from hermes_cli.config import load_config
        from tools.schemas import get_tool_definitions
        from tools.toolsets import _get_platform_tools
        get_tool_definitions(enabled_toolsets=sorted(_get_platform_tools(load_config(), "cli")), quiet_mode=True)
    else:
        sys.argv = ["hermes", *sys.argv[1:]]
        from hermes_cli.main import main
        try:
            main()
        except SystemExit:
            pass
""")


@pytest.mark.parametrize("argv", [["build"], ["--help"], ["tools", "list"]], ids=["tools[]", "--help", "tools list"])
def test_mcp_sdk_is_not_imported_before_a_connect(tmp_path: Path, argv: list[str]) -> None:
    env = {**os.environ, "HERMES_HOME": str(tmp_path / "home")}
    done = subprocess.run([sys.executable, "-c", _IMPORT_PROBE, *argv], cwd=REPO, env=env, capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL, check=False)
    loaded = [line for line in done.stdout.splitlines() if line.startswith("LOADED=")]
    assert loaded == ["LOADED="], (loaded, done.stderr[-2000:])
