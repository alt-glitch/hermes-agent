"""Plugin model providers' sign-in (plugin API 1.1), through the real `hermes` process.

- The directsdk port's `hermes auth add` stores a Claude login as a row of the provider's pool in `auth.json`,
  `hermes auth list` shows it, and the next turn hands that login to Claude Code (`fake_claude.py`).
- A provider whose credential expires is refreshed by its plugin before a request, once, even when two
  processes start a turn on the same profile at the same moment, and the fresh token is what the request carries
  and what the store keeps.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERMES = Path(sys.executable).with_name("hermes")
FAKE_CLAUDE = Path(__file__).with_name("fake_claude.py")
DIRECTSDK = "claude-subscription-directsdk-experimental"

TOKEN_MANIFEST = """\
[plugin]
id = "tokenprov"
name = "Token provider"
version = "1.0.0"
api = "1.1"

[[provider]]
id = "tokenprov"
label = "Token provider"
transport = "prov:stream"
sign_in = "prov:sign_in"
refresh = "prov:refresh"
"""

TOKEN_CODE = """\
import time

from hermes_plugin.provider import Credential


def sign_in(ui):
    secret = ui.ask("Token: ", secret=True)
    return Credential(kind="oauth", secret=secret, label="first", expires_at=time.time() + 5)


def refresh(credential, plugin):
    with open(plugin.data_dir / "refreshes.log", "a") as log:
        log.write(credential.secret + "\\n")
    time.sleep(1.0)  # a slow token endpoint: a second process must wait for this one, not refresh again
    return Credential(kind="oauth", secret=credential.secret + "-renewed", expires_at=time.time() + 3600)


def stream(call):
    token = call.credential.secret if call.credential else "none"
    yield {"choices": [{"index": 0, "delta": {"content": "token " + token}, "finish_reason": "stop"}],
           "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
"""


def run(home: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "CLAUDE_", "ANTHROPIC_"))}
    base.update(HERMES_HOME=str(home), NO_COLOR="1", COLUMNS="120", **(env or {}))
    return subprocess.run([str(HERMES), *args], env=base, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=120, check=False, cwd=home.parent)


def start(home: Path, *args: str) -> subprocess.Popen[str]:
    base = {k: v for k, v in os.environ.items() if not k.startswith("HERMES_")}
    base.update(HERMES_HOME=str(home), NO_COLOR="1")
    return subprocess.Popen([str(HERMES), *args], env=base, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, cwd=home.parent)


def test_directsdk_sign_in_is_a_pool_row_the_next_turn_uses(tmp_path: Path) -> None:
    home, login = tmp_path / "home", tmp_path / "claude-work"
    (home / "plugins" / DIRECTSDK).mkdir(parents=True)
    (home / "plugins" / DIRECTSDK / "plugin.yaml").write_text(f"name: {DIRECTSDK}\nkind: model-provider\n")
    login.mkdir()
    (home / "config.yaml").write_text(f"model:\n  provider: {DIRECTSDK}\n  default: sonnet\n")
    log = tmp_path / "cli.jsonl"
    cli = tmp_path / "claude"
    cli.write_text(f"#!/bin/sh\nFAKE_CLAUDE_LOG={log} exec {sys.executable} {FAKE_CLAUDE} \"$@\"\n")
    cli.chmod(0o755)
    env = {"CLAUDE_SUBSCRIPTION_DIRECTSDK_COMMAND": str(cli)}

    added = run(home, "auth", "add", DIRECTSDK, "--api-key", str(login), "--label", "work", env=env)
    assert added.returncode == 0, added.stderr
    assert added.stdout.strip() == f'Added {DIRECTSDK} credential #1: "work"'
    rows = json.loads((home / "auth.json").read_text())["credential_pool"][DIRECTSDK]
    assert [(r["label"], r["source"], r["access_token"]) for r in rows] == [
        ("work", "manual:claude_config_dir", f"claude-config-dir:{login}")]
    assert "#1  work" in run(home, "auth", "list", DIRECTSDK).stdout

    again = run(home, "auth", "add", DIRECTSDK, "--api-key", str(login), env=env)
    assert again.returncode == 1
    assert "already in this profile's" in again.stderr

    turn = run(home, "-z", "Say hello.", env=env)
    assert turn.returncode == 0, turn.stderr
    sent = json.loads(log.read_text().splitlines()[-1])
    assert sent["env"]["steering"]["CLAUDE_CONFIG_DIR"] == str(login)


def test_an_expiring_credential_is_refreshed_once_across_processes(tmp_path: Path) -> None:
    home = tmp_path / "home"
    plugin = home / "plugins" / "tokenprov"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(TOKEN_MANIFEST)
    (plugin / "prov.py").write_text(TOKEN_CODE)
    (home / "config.yaml").write_text("model:\n  provider: tokenprov\n  default: any-model\n")

    added = run(home, "auth", "add", "tokenprov", "--api-key", "secret-1")
    assert added.returncode == 0, added.stderr
    time.sleep(0.1)

    turns = [start(home, "-z", "Hi."), start(home, "-z", "Hi.")]
    outputs = [turn.communicate(timeout=120) for turn in turns]

    assert [turn.returncode for turn in turns] == [0, 0], outputs
    assert [out.strip() for out, _ in outputs] == ["token secret-1-renewed", "token secret-1-renewed"]
    assert (home / "plugin-data" / "tokenprov" / "refreshes.log").read_text() == "secret-1\n"
    row = json.loads((home / "auth.json").read_text())["credential_pool"]["tokenprov"][0]
    assert row["access_token"] == "secret-1-renewed"


MAINS_ROW_CODE = TOKEN_CODE.split("def refresh(", 1)[0] + """def refresh(credential, plugin):
    import json
    with open(plugin.data_dir / "refreshes.log", "a") as log:
        log.write(json.dumps({"secret": credential.secret, "extra": dict(credential.extra)}) + "\\n")
    # a rotating refresh token (google-ai-ultra's are single-use); a field named like Hermes' own is not taken
    return Credential(kind="oauth", secret=credential.secret + "-renewed", expires_at=time.time() + 3600,
                      extra={"refresh_token": "1//rotated", "email": credential.extra["email"], "priority": 99})


def stream(call):""" + TOKEN_CODE.split("def stream(call):", 1)[1]


def test_a_sign_in_the_previous_hermes_stored_is_refreshed_and_keeps_its_shape(tmp_path: Path) -> None:
    """(1.6) A row `main`'s plugin wrote (`PooledCredential.to_dict`: `expires_at_ms`, no `expires_at`, the plugin's
    own fields at the top level, e.g. google-ai-ultra's google_sub/email/refresh_token) is refreshed when due: the
    plugin gets those fields as `Credential.extra`, the request carries the fresh token, and the row keeps main's
    shape so the previous Hermes still reads it. Before, such a row never refreshed and died with its token."""
    home = tmp_path / "home"
    plugin = home / "plugins" / "tokenprov"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(TOKEN_MANIFEST)
    (plugin / "prov.py").write_text(MAINS_ROW_CODE)
    (home / "config.yaml").write_text("model:\n  provider: tokenprov\n  default: any-model\n")
    assert run(home, "auth", "add", "tokenprov", "--api-key", "ya29.old").returncode == 0
    store = json.loads((home / "auth.json").read_text())
    row = store["credential_pool"]["tokenprov"][0]
    for key in ("expires_at", "plugin_extra"):
        row.pop(key, None)
    row.update(source="manual:loopback_pkce", refresh_token="1//refresh", expires_at_ms=int(time.time() * 1000) + 5000,
               google_sub="1234", email="user@example.com", granted_scopes=["openid", "email"],
               storage_backend="file", request_count=0)
    (home / "auth.json").write_text(json.dumps(store))

    done = run(home, "-z", "Hi.")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "token ya29.old-renewed"
    asked = json.loads((home / "plugin-data" / "tokenprov" / "refreshes.log").read_text())
    assert asked == {"secret": "ya29.old", "extra": {
        "refresh_token": "1//refresh", "google_sub": "1234", "email": "user@example.com",
        "granted_scopes": ["openid", "email"], "storage_backend": "file", "source": "manual:loopback_pkce"}}
    kept = json.loads((home / "auth.json").read_text())["credential_pool"]["tokenprov"][0]
    assert kept["access_token"] == "ya29.old-renewed" and "plugin_extra" not in kept
    assert kept["expires_at_ms"] > int(time.time() * 1000) + 3000 * 1000
    assert {k: kept[k] for k in ("google_sub", "email", "refresh_token", "source", "priority")} == {
        "google_sub": "1234", "email": "user@example.com", "refresh_token": "1//rotated",
        "source": "manual:loopback_pkce", "priority": 0}


ACCOUNT_MANIFEST = TOKEN_MANIFEST.replace('api = "1.1"', 'api = "1.6"').replace(
    'refresh = "prov:refresh"\n', 'refresh = "prov:refresh"\naccount = "sub"\n')
ACCOUNT_CODE = TOKEN_CODE.replace(
    'return Credential(kind="oauth", secret=secret, label="first", expires_at=time.time() + 5)',
    'return Credential(kind="oauth", secret=secret, label=secret, expires_at=time.time() + 3600,\n'
    '                      extra={"sub": secret.split("-")[0]})')


def test_a_new_sign_in_to_the_same_account_replaces_its_row(tmp_path: Path) -> None:
    """(1.6) `[[provider]] account`: signing in again to an account replaces its row (main's google plugin
    replaced the pool row with the same `google_sub`); another account adds one."""
    home = tmp_path / "home"
    plugin = home / "plugins" / "tokenprov"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(ACCOUNT_MANIFEST)
    (plugin / "prov.py").write_text(ACCOUNT_CODE)
    for secret in ("alice-1", "alice-2", "bob-1"):
        added = run(home, "auth", "add", "tokenprov", "--api-key", secret)
        assert added.returncode == 0, added.stdout + added.stderr
    rows = json.loads((home / "auth.json").read_text())["credential_pool"]["tokenprov"]
    assert sorted((row["sub"], row["access_token"]) for row in rows) == [("alice", "alice-2"), ("bob", "bob-1")]
