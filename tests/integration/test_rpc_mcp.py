"""Desktop MCP verbs driven through a fresh profile and a disposable local MCP subprocess."""

import json
import sys
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_rpc_settings import Client
from tests.integration.test_tools_mcp_manage import SERVER
from tests.integration.test_tools_mcp_manage import oauth_world as oauth_world

from hermes.core.config.store import ConfigStore


@pytest.fixture
def backend(tmp_path: Path) -> Iterator[Client]:
    client = Client(tmp_path)
    try:
        yield client
    finally:
        client.close()


def ref(backend: Client, name: str) -> dict[str, Any]:
    return {"name": name, "revision": backend.ok("mcp.list")["revision"]}


def test_add_probe_and_filter_real_tools_then_remove(backend: Client, tmp_path: Path) -> None:
    backend.ok("session.follow", {"session": None})
    params = {**ref(backend, "desk"), "command": sys.executable, "args": [str(SERVER), "--mode", "tools,resources"]}
    assert backend.ok("mcp.add", params)["ok"]
    assert backend.events[-1] == {"kind": "config.changed", "keys": ["mcp_servers"]}
    assert backend.fails("mcp.add", {**params, **ref(backend, "desk")}) == "conflict"
    name = ref(backend, "desk")
    first = backend.ok("mcp.probe", name)
    assert first["ok"] and first["resources"]
    assert {"name": "echo", "description": "Echo the text back.", "enabled": True} in first["tools"]
    assert backend.ok("mcp.filter", {**name, "include": []})["ok"]
    assert backend.fails("mcp.probe", name) == "conflict"
    second = backend.ok("mcp.probe", ref(backend, "desk"))
    assert second["tools"] and not any(t["enabled"] for t in second["tools"])
    assert backend.ok("mcp.filter", {**ref(backend, "desk"), "include": None, "exclude": ["ec*"]})["ok"]
    third = backend.ok("mcp.probe", ref(backend, "desk"))
    states = {t["name"]: t["enabled"] for t in third["tools"]}
    assert states["add"] and not states["echo"]
    assert backend.ok("mcp.remove", ref(backend, "desk"))["ok"]
    assert "mcp_servers" not in ConfigStore(tmp_path).user()


def test_legacy_disable_and_filter_preserve_hidden_fields(backend: Client, tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("# keep\nmcp_servers:\n  desk:\n    command: sample\n    args: [opaque-token]\n"
                    "    disabled: true\n    tools: {resources: false, exclude: [ping]}\n"
                    "  other:\n    url: https://username:opaque-token@example.org/opaque-token?key=opaque-token\n"
                    "    headers: {Authorization: opaque-token}\n")
    listing = backend.ok("mcp.list")
    assert "opaque-token" not in json.dumps(listing)
    desk, remote = listing["servers"]
    assert not desk["enabled"] and remote["target"] == "example.org"
    prior = {"name": "desk", "revision": listing["revision"]}
    assert backend.ok("mcp.enable", {**prior, "enabled": True})["ok"]
    assert backend.fails("mcp.remove", prior) == "conflict"
    assert backend.ok("mcp.filter", {**ref(backend, "desk"), "include": ["echo"]})["ok"]
    entry = ConfigStore(tmp_path).user()["mcp_servers"]["desk"]
    assert entry["enabled"] and "disabled" not in entry and entry["args"] == ["opaque-token"]
    assert entry["tools"] == {"resources": False, "include": ["echo"]}
    assert path.read_text().startswith("# keep")


def test_invalid_and_unresolved_entries_do_not_run(backend: Client, tmp_path: Path) -> None:
    params = ref(backend, "notes")
    assert backend.fails("mcp.add", {**params, "url": "https://example.org",
                                     "headers": {"Authorization": "Bearer raw"}}) == "invalid_params"
    assert backend.fails("mcp.add", {**params, "command": "echo", "url": "https://example.org"}) == "invalid_params"
    assert backend.ok("mcp.add", {**params, "url": "https://example.org",
                                  "headers": {"Authorization": "Bearer ${MCP_MISSING_KEY}"}})["ok"]
    assert "MCP_MISSING_KEY" in backend.ok("mcp.list")["servers"][0]["problem"]
    assert backend.fails("mcp.probe", ref(backend, "notes")) == "unsupported"
    (tmp_path / ".env").write_text("HERMES_SAFE_MODE=1\n")
    assert "safe mode" in backend.ok("mcp.list")["servers"][0]["problem"]
    assert backend.fails("mcp.probe", ref(backend, "notes")) == "unsupported"


def test_oauth_browser_callback_then_revoke(backend: Client, oauth_world: Any, tmp_path: Path) -> None:
    auth, url = oauth_world
    assert backend.ok("mcp.add", {**ref(backend, "locked"), "url": url, "oauth": True})["ok"]
    name = ref(backend, "locked")
    assert not backend.ok("mcp.list")["servers"][0]["signed_in"]
    before = backend.ok("mcp.probe", name)
    assert not before["ok"] and "sign-in" in before["error"]
    link = backend.ok("mcp.login", name)["url"]
    assert link.startswith(f"{auth.url}/authorize?")
    urllib.request.urlopen(link, timeout=10).read()
    listing = backend.until("mcp.list", lambda row: row["servers"][0]["signed_in"])
    assert listing["servers"][0]["signed_in"] and "good-token" not in json.dumps(listing)
    assert backend.ok("mcp.probe", name)["ok"]
    assert backend.ok("mcp.logout", name)["ok"]
    assert not backend.ok("mcp.list")["servers"][0]["signed_in"]
    assert not (tmp_path / "mcp-tokens" / "locked.json").exists()


def test_a_handoff_after_rpc_start_keeps_mcp_list_but_refuses_profile_actions(
        backend: Client, tmp_path: Path) -> None:
    params = ref(backend, "desk")
    backend.ok("mcp.add", {**params, "command": sys.executable, "args": [str(SERVER)]})
    params = ref(backend, "desk")
    marker = tmp_path / "profiles_run_elsewhere/default.json"
    marker.parent.mkdir()
    marker.write_text("{}")
    (tmp_path / ".env").write_text("HERMES_SAFE_MODE=1\n")
    config = (tmp_path / "config.yaml").read_bytes()
    listing = backend.ok("mcp.list")
    assert listing["servers"][0]["name"] == "desk"
    assert "safe mode" not in listing["servers"][0]["problem"]
    for method in ("mcp.probe", "mcp.login", "mcp.logout", "mcp.remove"):
        assert backend.fails(method, params) == "unsupported"
    assert not (tmp_path / "logs/mcp-stderr.log").exists()
    assert (tmp_path / "config.yaml").read_bytes() == config
