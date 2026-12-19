"""An MCP server's API key from the desktop, and the servers' runtime status, through a real RPC server.

From `main`'s `mcp.servers.set_api_key` and `mcp.servers.status` (tui_gateway/methods_tools.py): the key goes to
the profile's `.env` and config.yaml keeps only a `${...}` reference; a pasted `Bearer ` prefix is dropped (#37792);
status reads what running conversations saw and never connects on its own (#133155, #89576, #142406).
"""

import json
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_rpc_settings import Client
from tests.integration.test_tools_mcp_manage import SERVER

from hermes.core.config.store import ConfigStore

PROVIDER = "model:\n  provider: custom\n  default: local-model\n  api_key: test\n  base_url: http://127.0.0.1:9/v1\n"


@pytest.fixture
def listener() -> Iterator[socket.socket]:
    """A port that records whether anything connected to it."""
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        sock.setblocking(False)
        yield sock


def _connected(sock: socket.socket) -> bool:
    try:
        conn, _ = sock.accept()
    except BlockingIOError:
        return False
    conn.close()
    return True


def _ref(client: Client, name: str) -> dict[str, Any]:
    return {"name": name, "revision": client.ok("mcp.list")["revision"]}


def _env(home: Path) -> str:
    path = home / ".env"
    return path.read_text() if path.exists() else ""


def test_a_bearer_token_goes_to_env_and_config_keeps_a_reference(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("mcp_servers:\n  notes:\n    url: https://example.org/mcp\n"
                                          "    headers: {X-Team: blue}\n  local:\n    command: notes-mcp\n")
    with closing(Client(tmp_path)) as client:
        saved = client.ok("mcp.set_key", {**_ref(client, "notes"), "value": "  Bearer sk-live-123  "})
        assert saved["env_var"] == "MCP_NOTES_API_KEY" and saved["revision"] == client.ok("mcp.list")["revision"]
        assert "sk-live-123" not in json.dumps(saved) and "sk-live-123" not in json.dumps(client.events)
        assert ConfigStore(tmp_path).env().get("MCP_NOTES_API_KEY") == "sk-live-123"
        notes = ConfigStore(tmp_path).user()["mcp_servers"]["notes"]
        assert notes["headers"] == {"X-Team": "blue", "Authorization": "Bearer ${MCP_NOTES_API_KEY}"}
        assert not client.ok("mcp.list")["servers"][1]["problem"]

        local = client.ok("mcp.set_key", {**_ref(client, "local"), "value": "Bearer kept", "env_var": "NOTES_TOKEN"})
        assert local["env_var"] == "NOTES_TOKEN"
        assert ConfigStore(tmp_path).env().get("NOTES_TOKEN") == "Bearer kept"   # a local server's value is its own
        assert ConfigStore(tmp_path).user()["mcp_servers"]["local"]["env"] == {"NOTES_TOKEN": "${NOTES_TOKEN}"}
        assert "sk-live-123" not in (tmp_path / "config.yaml").read_text()


@pytest.mark.parametrize("value", ["", "   ", "Bearer", "bearer   ", "Bearer  bearer"])
def test_an_empty_or_bare_bearer_value_is_refused_and_nothing_is_written(tmp_path: Path, value: str) -> None:
    config = "mcp_servers:\n  notes:\n    url: https://example.org/mcp\n"
    (tmp_path / "config.yaml").write_text(config)
    with closing(Client(tmp_path)) as client:
        assert client.fails("mcp.set_key", {**_ref(client, "notes"), "value": value}) == "invalid_params"
    assert (tmp_path / "config.yaml").read_text() == config and _env(tmp_path) == ""


def test_a_stale_revision_an_unknown_server_or_a_bad_variable_writes_nothing(tmp_path: Path) -> None:
    config = "mcp_servers:\n  notes:\n    url: https://example.org/mcp\n"
    (tmp_path / "config.yaml").write_text(config)
    with closing(Client(tmp_path)) as client:
        stale = {"name": "notes", "revision": "0" * 16, "value": "tok"}
        assert client.fails("mcp.set_key", stale) == "conflict"
        assert client.fails("mcp.set_key", {**_ref(client, "other"), "value": "tok"}) == "not_found"
        for bad in ("1ST", "WITH SPACE", "A=B"):
            assert client.fails("mcp.set_key", {**_ref(client, "notes"), "value": "tok", "env_var": bad}) == \
                "invalid_params"
        assert client.fails("mcp.set_key", {**_ref(client, "notes"), "value": "two\nlines"}) == "invalid_params"
    assert (tmp_path / "config.yaml").read_text() == config and _env(tmp_path) == ""


def test_status_without_a_running_conversation_never_connects(tmp_path: Path, listener: socket.socket) -> None:
    port = listener.getsockname()[1]
    (tmp_path / "config.yaml").write_text(
        f"mcp_servers:\n  remote:\n    url: http://127.0.0.1:{port}/mcp\n  signin:\n    url: http://127.0.0.1:{port}/o\n"
        f"    auth: oauth\n  off:\n    command: notes-mcp\n    enabled: false\n  far:\n    url: https://example.org/mcp\n"
        f"  six:\n    url: http://[::1]:{port}/mcp\n")
    with closing(Client(tmp_path)) as client:
        rows = {row["name"]: row for row in client.ok("mcp.status")["servers"]}
        assert not _connected(listener)
    assert {name: (row["status"], row["connected"], row["disabled"], row["source"], row["local"])
            for name, row in rows.items()} == {
        "remote": ("configured", False, False, "config", True), "signin": ("configured", False, False, "config", True),
        "off": ("disabled", False, True, "config", True), "far": ("configured", False, False, "config", False),
        "six": ("configured", False, False, "config", True)}
    assert rows["remote"]["transport"] == "http" and rows["off"]["transport"] == "stdio"


def test_status_reports_what_an_open_conversation_connected(tmp_path: Path, listener: socket.socket) -> None:
    port = listener.getsockname()[1]
    (tmp_path / "config.yaml").write_text(
        PROVIDER + f"mcp_servers:\n  desk:\n    command: {json.dumps(sys.executable)}\n"
        f"    args: [{json.dumps(str(SERVER))}]\n  later:\n    url: http://127.0.0.1:{port}/mcp\n    lazy: true\n")
    with closing(Client(tmp_path)) as client:
        assert client.ok("mcp.status")["servers"][0]["status"] == "configured"
        client.ok("session.info", {"session": "fresh", "create": {}})
        seen = client.until("mcp.status", lambda r: r["servers"][0]["status"] == "connected")
        desk, later = seen["servers"]
        assert desk["connected"] and desk["tools"] > 0 and not desk["needs_auth"]
        assert later["status"] == "lazy" and not later["connected"]
        assert not _connected(listener)   # a lazy server starts on its first call, not on a status read


def test_config_wins_over_a_conversation_that_still_holds_a_server(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        PROVIDER + f"mcp_servers:\n  desk:\n    command: {json.dumps(sys.executable)}\n"
        f"    args: [{json.dumps(str(SERVER))}]\n  spare:\n    command: {json.dumps(sys.executable)}\n"
        f"    args: [{json.dumps(str(SERVER))}]\n")
    with closing(Client(tmp_path)) as client:
        client.ok("session.info", {"session": "fresh", "create": {}})
        client.until("mcp.status", lambda r: all(row["status"] == "connected" for row in r["servers"]))
        assert client.ok("mcp.enable", {**_ref(client, "desk"), "enabled": False})["ok"]
        assert client.ok("mcp.remove", _ref(client, "spare"))["ok"]
        rows = {row["name"]: row for row in client.ok("mcp.status")["servers"]}
    assert list(rows) == ["desk"]
    assert (rows["desk"]["status"], rows["desk"]["disabled"], rows["desk"]["source"]) == ("disabled", True, "config")


def _counting(home: Path) -> tuple[str, Path]:
    """A stdio server entry that appends a line to a file each time it is started."""
    starts = home / "starts"
    script = f"echo start >> {json.dumps(str(starts))}; exec {json.dumps(sys.executable)} {json.dumps(str(SERVER))}"
    return f"    command: /bin/sh\n    args: [-c, {json.dumps(script)}]\n", starts


def _starts(path: Path) -> int:
    return len(path.read_text().splitlines()) if path.exists() else 0


def test_a_test_reads_an_open_conversations_live_tools_and_refresh_connects(tmp_path: Path) -> None:
    """main probe_or_live_mcp_server: a test of a server an open conversation holds live answers from that
    connection, opening no second one (single-session servers evict the first, #89576); `refresh` connects."""
    entry, starts = _counting(tmp_path)
    (tmp_path / "config.yaml").write_text(PROVIDER + "mcp_servers:\n  desk:\n" + entry)
    with closing(Client(tmp_path)) as client:
        cold = client.ok("mcp.probe", _ref(client, "desk"))
        assert cold["ok"] and _starts(starts) == 1   # no conversation: one connection, closed again
        client.ok("session.info", {"session": "fresh", "create": {}})
        client.until("mcp.status", lambda r: r["servers"][0]["status"] == "connected")
        held = _starts(starts)
        live = client.ok("mcp.probe", _ref(client, "desk"))
        assert live["ok"] and _starts(starts) == held
        assert sorted(t["name"] for t in live["tools"]) == sorted(t["name"] for t in cold["tools"])
        assert client.ok("mcp.probe", {**_ref(client, "desk"), "refresh": True})["ok"]
        assert _starts(starts) == held + 1


def test_an_oauth_server_that_answers_without_a_token_is_not_signed_in(tmp_path: Path) -> None:
    """main #34807: a server that lists tools anonymously must not pass for a completed sign-in."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, str(SERVER), "--mode", "tools", "--http", str(port)],
                            stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None and proc.stdout.readline().startswith("listening")
        (tmp_path / "config.yaml").write_text(
            f"mcp_servers:\n  open:\n    url: http://127.0.0.1:{port}/mcp\n    auth: oauth\n"
            f"  plain:\n    url: http://127.0.0.1:{port}/mcp\n")
        with closing(Client(tmp_path)) as client:
            refused = client.ok("mcp.probe", _ref(client, "open"))
            assert (refused["ok"], refused["tools"], refused["error"]) == (
                False, [], "OAuth authentication required — no token found.")
            assert "hermes mcp login open" in refused["next_step"]
            assert client.ok("mcp.probe", _ref(client, "plain"))["ok"]
    finally:
        proc.kill()
        proc.wait()
