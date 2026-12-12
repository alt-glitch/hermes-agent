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


def test_a_marked_home_allows_mcp_inventory_without_launching_or_clearing_credentials(tmp_path: Path) -> None:
    from hermes.tools.mcp.client.oauth import Tokens

    _profile(tmp_path, {"local": {"command": sys.executable, "args": [str(SERVER)]},
                        "remote": {"url": "http://127.0.0.1:9", "auth": "oauth"}})
    tokens = Tokens(tmp_path, "remote")
    tokens.save({"access_token": "test-only-token"})
    marker = tmp_path / "profiles_run_elsewhere/default.json"
    marker.parent.mkdir()
    marker.write_text("{}")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert run(["mcp", "list"], tmp_path).returncode == 0
    assert run(["mcp", "get", "local", "--json"], tmp_path).returncode == 0
    probe = run(["mcp", "get", "local", "--json", "--probe"], tmp_path)
    assert probe.returncode == 1
    assert "runs elsewhere" in json.loads(probe.stdout)["probe"]["error"]
    for action in (["logout", "remote"], ["logout", "--all"], ["login", "remote"], ["test", "remote"]):
        done = run(["mcp", *action], tmp_path)
        assert done.returncode != 0 and "runs elsewhere" in done.stdout + done.stderr
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    marker.unlink()
    assert run(["mcp", "logout", "remote"], tmp_path).returncode == 0
    assert not tokens.present()


@pytest.mark.parametrize("transport", ["stdio", "http"])
def test_an_mcp_transport_created_before_handoff_never_opens_after_it(
        tmp_path: Path, transport: str) -> None:
    from hermes.tools.mcp.client.connection import Connection, Hooks

    entry = {"command": sys.executable} if transport == "stdio" else {"url": "http://127.0.0.1:9"}
    home = Home.at(tmp_path)
    cfg = commands.parse(home, "sample", entry, {}, str(tmp_path))
    opened = []

    def forbidden(server):
        opened.append(server)
        raise ValueError("unexpected transport")

    conn = Connection(cfg, environ={"HERMES_HOME": str(home.path)}, cwd=str(tmp_path), stderr_log=None,
                      hooks=Hooks(server_request=lambda *_: {}), transports=forbidden)
    marker = tmp_path / "profiles_run_elsewhere/default.json"
    marker.parent.mkdir()
    marker.write_text("{}")
    try:
        conn.start()
        conn.settled(2)
        assert opened == []
        assert "runs elsewhere" in conn.error
    finally:
        conn.close()


def test_mcp_oauth_checks_ownership_before_discovery_refresh_and_commit(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.tools.mcp.client import oauth

    url = "http://127.0.0.1:9"
    tokens = oauth.Tokens(tmp_path, "remote", url)
    tokens.save({"access_token": "original", "refresh_token": "sample", "expires_at": 1})
    marker = tmp_path / "profiles_run_elsewhere/default.json"
    marker.parent.mkdir()
    marker.write_text("{}")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    monkeypatch.setattr(oauth, "discover", lambda *_: pytest.fail("contacted the profile's OAuth server"))
    with pytest.raises(ValueError, match="runs elsewhere"):
        oauth.authorize(tmp_path, "remote", url)
    with pytest.raises(ValueError, match="runs elsewhere"):
        oauth.authorize_device(tmp_path, "remote", url, {}, lambda *_: None)
    with pytest.raises(ValueError, match="runs elsewhere"):
        tokens.complete({}, {}, {"access_token": "replacement"})
    assert tokens.bearer() is None and not tokens.refresh()
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("stage", ["discovery", "refresh", "replacement"])
def test_a_handoff_during_refresh_preserves_the_new_owners_grant(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, stage: str) -> None:
    from hermes.tools.mcp.client import oauth

    home = tmp_path / "home"
    home.mkdir()
    url = "http://127.0.0.1:9"
    tokens = oauth.Tokens(home, "sample", url)
    tokens.complete({"client_id": "fixture"}, {}, {"access_token": "prior", "refresh_token": "old", "expires_at": 1})
    grants = home / "mcp-tokens"
    replacement = {"access_token": "new-owner", "refresh_token": "new"}
    contacts = []

    def handoff() -> None:
        if stage == "replacement":
            home.rename(tmp_path / "retired")
            grants.mkdir(parents=True)
        else:
            marker = home / "profiles_run_elsewhere/default.json"
            marker.parent.mkdir()
            marker.write_text("{}")
        (grants / "sample.json").write_text(json.dumps(replacement))

    def discovery(endpoint, _owner):
        assert endpoint == url
        if stage == "discovery":
            handoff()
        return {"token_endpoint": url}

    def refresh(endpoint, fields, client):
        contacts.append(endpoint)
        if stage != "discovery":
            handoff()
        return {"access_token": "late-answer", "refresh_token": "rotated"}

    monkeypatch.setattr(oauth, "discover", discovery)
    monkeypatch.setattr(oauth, "_post_form", refresh)
    assert tokens.bearer() is None
    assert contacts == ([] if stage == "discovery" else [url])
    assert json.loads((grants / "sample.json").read_text()) == replacement
    if stage == "discovery":
        assert json.loads((grants / "sample.meta.json").read_text()) == {}
    else:
        assert "sign in" in caplog.text.lower()
        assert all(secret not in caplog.text for secret in ("new-owner", "late-answer", "rotated"))
    assert tokens.bearer() is None and not tokens.refresh()


def test_mcp_add_cannot_save_after_a_handoff_during_selection(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from hermes.cli.argv import scan
    from hermes.cli.commands.mcp import install
    from hermes.cli.context import Context
    from hermes.cli.table.mcp import Add

    args = Add.defaults()
    args.name, args.mcp_command = "sample", sys.executable
    args.env = ["SAMPLE_API_KEY=fake-only"]
    ctx = Context(scan(["mcp", "add", "sample"]), Home.at(tmp_path), {}, args)
    monkeypatch.setattr(commands, "probe", lambda *args, **kwargs: commands.Probe(True, 0))

    def transfer(*_):
        marker = tmp_path / "profiles_run_elsewhere/default.json"
        marker.parent.mkdir()
        marker.write_text("{}")
        return True

    monkeypatch.setattr(install, "_select", transfer)
    assert install.add(ctx) == 1
    assert "runs elsewhere" in capsys.readouterr().out
    assert not (tmp_path / ".env").exists()
    assert not commands.servers(ctx.home)


def test_mcp_discovery_stops_following_metadata_after_handoff(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.tools.mcp.client import oauth

    requests = []

    def discover(url):
        requests.append(url)
        marker = tmp_path / "profiles_run_elsewhere/default.json"
        marker.parent.mkdir(exist_ok=True)
        marker.write_text("{}")
        return None

    monkeypatch.setattr(oauth, "_get_json", discover)
    with pytest.raises(ValueError, match="runs elsewhere"):
        oauth.authorize_device(tmp_path, "remote", "http://127.0.0.1:9/mcp", {}, lambda *_: None)
    assert requests == ["http://127.0.0.1:9/.well-known/oauth-protected-resource/mcp"]
    assert not (tmp_path / "mcp-tokens").exists()


@pytest.mark.parametrize("action", ["login", "logout", "changed_client", "changed_endpoint"])
def test_late_mcp_refresh_cannot_undo_login_or_logout(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    from hermes.tools.mcp.client import oauth

    tokens = oauth.Tokens(tmp_path, "sample")
    meta = {"token_endpoint": "http://127.0.0.1:9"}
    original = {"access_token": "old", "refresh_token": "original"}
    tokens.complete({"client_id": "first"}, meta, original)
    replacement = {"access_token": "second", "refresh_token": "other"} if action == "login" else original

    def refresh(*_):
        current = oauth.Tokens(tmp_path, "sample")
        if action == "logout":
            current.clear()
        elif action == "changed_endpoint":
            current.complete({"client_id": "first"}, {**meta, "token_endpoint": "http://127.0.0.1:9/next"}, original)
        else:
            current.complete({"client_id": "next"}, meta, replacement)
        return {"access_token": "late-refresh"}

    monkeypatch.setattr(oauth, "_post_form", refresh)
    assert not tokens.refresh()
    assert tokens.stored() == (None if action == "logout" else replacement)


def test_an_unchanged_mcp_login_can_still_refresh_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.tools.mcp.client import oauth

    tokens = oauth.Tokens(tmp_path, "sample")
    tokens.complete({"client_id": "matching"}, {"token_endpoint": "http://127.0.0.1:9"},
                    {"access_token": "expired", "refresh_token": "keep", "expires_at": 1})
    requests = []

    def refresh(endpoint, fields, client):
        requests.append((fields["refresh_token"], client["client_id"]))
        return {"access_token": "new", "expires_in": 3600}

    monkeypatch.setattr(oauth, "_post_form", refresh)
    assert tokens.bearer() == "new"
    assert tokens.refresh(stale="expired")
    assert (tokens.stored() or {})["refresh_token"] == "keep"
    assert requests == [("keep", "matching")]
