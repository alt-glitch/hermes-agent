"""MCP command lifecycle and safety with isolated real profile files."""

import json
import sys
from pathlib import Path

import pytest
from tests.integration.test_cli_entry import run
from tests.integration.test_tools_mcp_manage import SERVER

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.tools.mcp import commands


def _profile(home: Path, entries: dict) -> None:
    path = home / "config.yaml"
    path.write_text(json.dumps({"_config_version": 57, "mcp_servers": entries}))


def test_probe_uses_the_real_server_and_returns_tools_as_structured_data(tmp_path: Path) -> None:
    _profile(tmp_path, {"sample": {"command": sys.executable, "args": [str(SERVER)]}})
    done = run(["mcp", "get", "sample", "--probe", "--json"], tmp_path)
    assert done.returncode == 0, (done.stdout, done.stderr)
    result = json.loads(done.stdout)
    assert result["probe"]["ok"]
    assert result["probe"]["tools"][0] == {"name": "echo", "description": "Echo the text back."}
    assert "server started" in (tmp_path / "logs/mcp-stderr.log").read_text()


def test_missing_server_and_broken_command_have_distinct_exit_codes(tmp_path: Path) -> None:
    _profile(tmp_path, {"sample": {"command": str(tmp_path / "missing"), "connect_timeout": 1}})
    assert run(["mcp", "test", "missing"], tmp_path).returncode == 3
    done = run(["mcp", "get", "sample", "--probe", "--json"], tmp_path)
    assert done.returncode == 1
    result = json.loads(done.stdout)
    assert result["probe"]["ok"] is False and result["probe"]["error"]


def test_get_does_not_resolve_secrets_or_display_literal_credentials(tmp_path: Path) -> None:
    secret = "fictional-token-for-testing"
    _profile(tmp_path, {"sample": {"command": "launcher", "args": ["--token", secret, "--api-key=" + secret,
        "${DISPLAY_KEY}"], "env": {"PRIVATE": secret}, "headers": {"Authorization": "Bearer " + secret}}})
    (tmp_path / ".env").write_text("DISPLAY_KEY=" + secret)
    done = run(["mcp", "get", "sample", "--json"], tmp_path)
    assert done.returncode == 0 and secret not in done.stdout + done.stderr
    assert secret not in run(["mcp", "list"], tmp_path).stdout
    assert json.loads(done.stdout)["args"] == ["--token", "***", "--api-key=***", "${DISPLAY_KEY}"]


def test_removal_cannot_delete_a_replacement_or_clear_its_credentials(tmp_path: Path) -> None:
    profile = Home.at(tmp_path)
    entry = commands.add(profile, "name", command="old")
    commands.add(profile, "name", command="replacement")
    tokens = tmp_path / "mcp-tokens"
    tokens.mkdir()
    (tokens / "name.json").write_text('{"access_token":"synthetic"}')
    with pytest.raises(commands.Refused):
        commands.remove(profile, "name", expected=entry)
    assert commands.signed_in(profile, "name")
    assert commands.get(profile, "name")["command"] == "replacement"
    assert run(["mcp", "logout", "name"], tmp_path).returncode == 0
    assert not commands.signed_in(profile, "name")
    assert ConfigStore(tmp_path).user()["mcp_servers"]["name"]["command"] == "replacement"


def test_admin_managed_entry_cannot_be_enabled(tmp_path: Path) -> None:
    _profile(tmp_path, {"sample": {"command": "name", "enabled": False}})
    admin = tmp_path / "admin"
    admin.mkdir()
    _profile(admin, {"sample": {"enabled": False}})
    result = run(["mcp", "enable", "sample"], tmp_path, HERMES_MANAGED_DIR=str(admin))
    assert result.returncode == 1 and "administrator-managed" in result.stdout
    assert not commands.get(Home.at(tmp_path), "sample")["enabled"]


def _answer(home: Path, arguments: list[str], text: str) -> tuple[int, str]:
    import subprocess

    from tests.integration.test_cli_entry import NEW, clean_env

    done = subprocess.run([str(NEW), "mcp", *arguments], env=clean_env(HERMES_HOME=str(home), HOME=str(home)),
                          cwd=home, input=text, text=True, capture_output=True, timeout=30)
    return done.returncode, done.stdout + done.stderr


def test_add_discovery_and_refusal_keep_credentials_out_of_output(tmp_path: Path) -> None:
    _profile(tmp_path, {})
    args = ["add", "my.server", "--command", sys.executable, "--env", "DEMO_API_KEY=outside",
            "NAME=keep=equals", "--args", str(SERVER)]
    code, output = _answer(tmp_path, args, "n\n")
    assert code == 0 and "outside" not in output
    assert not commands.servers(Home.at(tmp_path)) and not (tmp_path / ".env").exists()
    code, output = _answer(tmp_path, args, "y\n")
    assert code == 0 and "outside" not in output and "10/10 tools enabled" in output
    assert "outside" not in (tmp_path / "config.yaml").read_text()
    assert (tmp_path / ".env").read_text() == "MCP_MY_SERVER_DEMO_API_KEY=outside\n"
    cfg = commands.servers(Home.at(tmp_path))["my.server"]
    assert cfg["env"] == {"DEMO_API_KEY": "${MCP_MY_SERVER_DEMO_API_KEY}", "NAME": "keep=equals"}
    assert _answer(tmp_path, ["add", "my.server", "--preset", "codex"], "")[0] == 0
    assert commands.servers(Home.at(tmp_path))["my.server"] == cfg


def test_a_failed_probe_only_saves_disabled_after_opt_in(tmp_path: Path) -> None:
    args = ["add", "bad", "--", "a-command-that-is-missing"]
    assert _answer(tmp_path, args, "")[0] == 0
    assert not commands.servers(Home.at(tmp_path))
    code, output = _answer(tmp_path, args, "yes\n")
    assert code == 0 and "to config (disabled)" in output
    assert commands.get(Home.at(tmp_path), "bad")["enabled"] is False


def test_checklist_keeps_dynamic_exclusions_and_explicit_empty_selection() -> None:
    from hermes.cli.commands.mcp.selection import updated

    names = ["list", "read", "write", "admin_update"]
    current = {"prompts": False, "exclude": ["admin_*", "read", "deprecated"]}
    assert updated(current, names, frozenset({0, 1, 3})) == {
        "prompts": False, "exclude": ["admin_*", "deprecated", "write"]}
    assert updated({"resources": False}, names, frozenset()) == {"resources": False, "include": []}
    assert updated({"include": ["read"]}, names, frozenset(range(4))) == {}
