"""A configured MCP server reaches a real conversation: `hermes -z` with `mcp_servers.probe` (a stdio server)
offers and calls the server's tools. Sessions own the connections they start."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tests.e2e import fake_provider

HERMES = Path(sys.executable).with_name("hermes")
SERVER = Path(__file__).parents[1] / "integration" / "mcp_servers" / "server.py"


def _offered(body: dict) -> set[str]:
    """Tool names in tools[] plus the deferred ones the tool_search catalog names."""
    names = {t["function"]["name"] for t in body.get("tools", [])}
    for tool in body.get("tools", []):
        if tool["function"]["name"] == "tool_search":
            names |= {w.strip("`,.:") for w in tool["function"].get("description", "").split()
                      if w.strip("`,.:").startswith("mcp__")}
    return names


@pytest.mark.platforms("posix")
def test_a_configured_mcp_server_serves_a_session(tmp_path: Path) -> None:
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    home.mkdir()
    work.mkdir()
    steps = [{"tool_calls": [{"name": "mcp__probe__echo", "arguments": {"text": "ping-through-mcp"}}]},
             {"text": "Done."}]
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
            f"mcp_servers:\n  probe:\n    command: {sys.executable}\n    args: [\"{SERVER}\"]\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), "-z", "Echo something through the probe server."], cwd=work, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    bodies = [r["body"] for r in fake_provider.requests(log)]
    assert "mcp__probe__echo" in _offered(bodies[0]), sorted(_offered(bodies[0]))
    results = [m for m in bodies[-1]["messages"] if m.get("role") == "tool"]
    assert results and "ping-through-mcp" in results[0]["content"], results


@pytest.mark.platforms("posix")
def test_a_plugins_mcp_server_joins_the_profiles(tmp_path: Path) -> None:
    """A plugin's `[[mcp]]` server (its script inside the plugin folder, run there) serves a session like a
    configured one; `plugins.mcp_tools.<name>` filters its tools as in `main`."""
    home, work, log = tmp_path / "home", tmp_path / "work", tmp_path / "requests.jsonl"
    folder = home / "plugins" / "pluggy"
    folder.mkdir(parents=True)
    work.mkdir()
    (folder / "server.py").write_bytes(SERVER.read_bytes())
    (folder / "plugin.toml").write_text(
        '[plugin]\nid = "pluggy"\nname = "pluggy"\nversion = "1"\napi = 1\n\n'
        f'[[mcp]]\nname = "pluggy"\ncommand = "{sys.executable}"\nargs = ["server.py"]\n')
    steps = [{"tool_calls": [{"name": "mcp__pluggy__echo", "arguments": {"text": "ping-from-plugin"}}]},
             {"text": "Done."}]
    server = fake_provider.serve(steps, log)
    try:
        port = server.server_address[1]
        (home / "config.yaml").write_text(
            f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{port}/v1\n"
            "plugins:\n  enabled: [pluggy]\n  mcp_tools:\n    pluggy:\n      exclude: [add]\n")
        (home / ".env").write_text("OPENAI_API_KEY=sk-fake-key-for-tests\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
        env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1")
        proc = subprocess.run([str(HERMES), "-z", "Echo through the plugin's server."], cwd=work, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180, check=False)
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stderr
    bodies = [r["body"] for r in fake_provider.requests(log)]
    offered = _offered(bodies[0])
    assert "mcp__pluggy__echo" in offered and "mcp__pluggy__add" not in offered, sorted(offered)
    results = [m for m in bodies[-1]["messages"] if m.get("role") == "tool"]
    assert results and "ping-from-plugin" in results[0]["content"], results


def _profile(tmp_path: Path) -> str:
    # Record the actual working directory and process identity at startup.
    script = tmp_path / "start.py"
    script.write_text(
        "import os, runpy\n"
        "from pathlib import Path\n"
        "Path('started').write_text(str(os.getpid()))\n"
        f"runpy.run_path({str(SERVER)!r}, run_name='__main__')\n")
    return (f"mcp_servers:\n  probe:\n    command: {sys.executable}\n    args: [{json.dumps(str(script))}]\n"
            "mcp_discovery_timeout: 15\n")


@pytest.mark.platforms("posix")
def test_two_open_chats_have_independent_server_lifetimes(tmp_path: Path) -> None:
    from tests.integration.test_agent_session import provider

    from hermes.agent import Session

    one, two = tmp_path / "first", tmp_path / "second"
    one.mkdir()
    two.mkdir()
    with provider(tmp_path, [], _profile(tmp_path)) as (home, env, _):
        with Session.open(home, environ=env, cwd=one) as first:
            assert first.surface.lookup("mcp__probe__echo")
            pid = int((one / "started").read_text())
            with Session.open(home, environ=env, cwd=two) as second:
                assert second.surface.lookup("mcp__probe__echo")
                other = int((two / "started").read_text())
                assert other != pid
            with pytest.raises(ProcessLookupError):
                os.kill(other, 0)
            os.kill(pid, 0)
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("mode", ["safe", "disabled", "filtered"])
def test_unavailable_server_does_not_start(tmp_path: Path, mode: str) -> None:
    from tests.integration.test_agent_session import provider

    from hermes.agent import Session, SessionOptions

    config = _profile(tmp_path)
    if mode == "disabled":
        config = config.replace("  probe:\n", "  probe:\n    enabled: false\n")
    options = SessionOptions(toolsets=("file",) if mode == "filtered" else None)
    with provider(tmp_path, [], config) as (home, env, _):
        if mode == "safe":
            env["HERMES_SAFE_MODE"] = "1"
        with Session.open(home, environ=env, cwd=tmp_path, options=options) as session:
            assert not session.surface.lookup("mcp__probe__echo")
        assert not (tmp_path / "started").exists()
