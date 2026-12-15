"""Password managers beside the local vault, through the RPC server with stand-in `bw` and `op` CLIs on PATH
(main tui_gateway/methods_vault.py over agent/vault_backends).

The stand-ins behave as the real CLIs' non-interactive contracts do: `bw unlock --raw --passwordenv VAR` reads
the master password from that variable, `op signin --raw` reads it from stdin, each prints a session token, and
listing refuses without it. They log their argv, so the master password can be shown never to reach one.
"""

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_rpc_settings import Client

BW_PASSWORD = "correct horse battery"
OP_PASSWORD = "op master words"

BW = f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open({{log!r}}, "a") as log:
    log.write(json.dumps(["bw", *args]) + "\\n")
if args[:2] == ["unlock", "--raw"]:
    if os.environ.get(args[args.index("--passwordenv") + 1]) == {BW_PASSWORD!r}:
        print("BW-TOKEN")
        sys.exit(0)
    print("Invalid master password.", file=sys.stderr)
    sys.exit(1)
if os.environ.get("BW_SESSION") != "BW-TOKEN":
    print("Vault is locked.", file=sys.stderr)
    sys.exit(1)
if args[:2] == ["list", "items"]:
    print(json.dumps([
        {{"id": "b1", "type": 1, "name": "Dev site", "creationDate": "2026-01-02T00:00:00Z",
          "login": {{"username": "fixture@example.test",
                    "uris": [{{"uri": "https://APP.example:443/login"}}, {{"uri": "androidapp://x"}}]}}}},
        {{"id": "b2", "type": 1, "name": "Never filled",
          "login": {{"uris": [{{"uri": "https://n.example", "match": 5}}]}}}},
        {{"id": "b3", "type": 2, "name": "A note"}},
    ]))
"""

OP = f"""#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open({{log!r}}, "a") as log:
    log.write(json.dumps(["op", *args]) + "\\n")
if args[:2] == ["signin", "--raw"]:
    if sys.stdin.readline().rstrip("\\n") == {OP_PASSWORD!r}:
        print("OP-TOKEN")
        sys.exit(0)
    print("[ERROR] authentication failed", file=sys.stderr)
    sys.exit(1)
if os.environ.get("OP_SESSION") != "OP-TOKEN" and os.environ.get("OP_SERVICE_ACCOUNT_TOKEN") != "ops_service":
    print("[ERROR] You are not currently signed in.", file=sys.stderr)
    sys.exit(1)
if args[:2] == ["item", "list"]:
    print(json.dumps([{{"id": "o1", "title": "Shop", "urls": [{{"href": "https://shop.example/"}}],
                       "additional_information": "buyer", "created_at": "2026-02-03T00:00:00Z"}}]))
"""


def _install(directory: Path, name: str, body: str, log: Path) -> None:
    path = directory / name
    path.write_text(body.replace("{log!r}", repr(str(log))))
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def managers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Both stand-ins on PATH; returns their argv log."""
    bin_dir, log = tmp_path / "bin", tmp_path / "argv.log"
    bin_dir.mkdir()
    _install(bin_dir, "bw", BW, log)
    _install(bin_dir, "op", OP, log)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


def _by_name(sources: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["name"]: row for row in sources["sources"]}


def test_without_a_manager_cli_both_rows_read_not_installed(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(home / "empty-bin"))
    client = Client(home)
    try:
        rows = _by_name(client.ok("vault.sources"))
    finally:
        client.close()
    assert rows["local"] == {"name": "local", "display_name": "Hermes vault", "enabled": True,
                             "needs_unlock": False, "unlocked": True, "installed": True}
    for name, shown in (("onepassword", "1Password"), ("bitwarden", "Bitwarden")):
        assert rows[name] == {"name": name, "display_name": shown, "enabled": False, "needs_unlock": True,
                              "unlocked": False, "installed": False}


def test_unlock_lists_a_managers_logins_and_lock_forgets_them(home: Path, managers: Path) -> None:
    client = Client(home)
    try:
        rows = _by_name(client.ok("vault.sources"))
        assert rows["bitwarden"]["installed"] and rows["bitwarden"]["enabled"]
        assert not rows["bitwarden"]["unlocked"]
        assert client.ok("vault.list")["items"] == []
        wrong = client.call("vault.unlock", {"name": "bitwarden", "password": "not it"})
        assert wrong["error"]["message"] == "Bitwarden unlock failed: Invalid master password."
        client.ok("vault.unlock", {"name": "bitwarden", "password": BW_PASSWORD})
        assert _by_name(client.ok("vault.sources"))["bitwarden"]["unlocked"] is True
        items = client.ok("vault.list")["items"]
        # Logins only, a "Never" match is no fill target, and the origin is what a browser serializes.
        assert [(i["id"], i["label"], i["origin"], i["identifier"], i["backend"]) for i in items] == [
            ("bw:b1", "Dev site", "https://app.example", "fixture@example.test", "bitwarden")]
        client.ok("vault.lock", {"name": "bitwarden"})
        assert _by_name(client.ok("vault.sources"))["bitwarden"]["unlocked"] is False
        assert client.ok("vault.list")["items"] == []
    finally:
        client.close()
    calls = [json.loads(line) for line in managers.read_text().splitlines()]
    assert all(BW_PASSWORD not in arg and "not it" not in arg for call in calls for arg in call)


def test_op_signs_in_with_the_password_on_stdin_and_a_service_token_needs_no_unlock(home: Path,
                                                                                    managers: Path) -> None:
    client = Client(home)
    try:
        client.ok("vault.unlock", {"name": "onepassword", "password": OP_PASSWORD})
        items = client.ok("vault.list")["items"]
        assert [(i["id"], i["origin"], i["identifier"], i["backend"]) for i in items] == [
            ("op:o1", "https://shop.example", "buyer", "onepassword")]
        client.ok("vault.lock", {})
        assert _by_name(client.ok("vault.sources"))["onepassword"]["unlocked"] is False
    finally:
        client.close()
    assert all(OP_PASSWORD not in arg for line in managers.read_text().splitlines() for arg in json.loads(line))
    # A service-account token in the profile's secrets: never locked, no prompt.
    (home / ".env").write_text("OP_SERVICE_ACCOUNT_TOKEN=ops_service\n")
    client = Client(home)
    try:
        assert _by_name(client.ok("vault.sources"))["onepassword"]["unlocked"] is True
        assert [i["id"] for i in client.ok("vault.list")["items"]] == ["op:o1"]
    finally:
        client.close()


def test_turning_a_manager_off_locks_it_and_writes_only_the_opt_out(home: Path, managers: Path) -> None:
    (home / "config.yaml").write_text("model:\n  default: fixture-model\n")
    client = Client(home)
    try:
        client.ok("vault.unlock", {"name": "bitwarden", "password": BW_PASSWORD})
        assert client.ok("vault.source.set", {"name": "bitwarden", "enabled": False}) == {
            "name": "bitwarden", "enabled": False}
        row = _by_name(client.ok("vault.sources"))["bitwarden"]
        assert (row["installed"], row["enabled"], row["unlocked"]) == (True, False, False)
        assert "enabled: false" in (home / "config.yaml").read_text()
        refused = client.call("vault.unlock", {"name": "bitwarden", "password": BW_PASSWORD})
        assert refused["error"]["message"] == "bitwarden is not an enabled password manager"
        client.ok("vault.source.set", {"name": "bitwarden", "enabled": True})
        assert _by_name(client.ok("vault.sources"))["bitwarden"]["enabled"] is True
        # Back on: still locked (turning it off forgot the session).
        assert _by_name(client.ok("vault.sources"))["bitwarden"]["unlocked"] is False
        assert client.call("vault.source.set", {"name": "lastpass", "enabled": True})["error"]["message"] == (
            "unknown vault source: lastpass")
    finally:
        client.close()
    text = (home / "config.yaml").read_text()
    assert "enabled: false" not in text and "default: fixture-model" in text


def test_an_empty_master_password_is_refused_before_any_cli_runs(home: Path, managers: Path) -> None:
    client = Client(home)
    try:
        reply = client.call("vault.unlock", {"name": "onepassword", "password": ""})
    finally:
        client.close()
    assert reply["error"]["message"] == "master password is required"
    assert not managers.exists()


def test_a_refused_off_switch_leaves_the_manager_on_and_unlocked(home: Path, managers: Path) -> None:
    """main refuses the write before it locks: a switch that did not save must not lock what it left on."""
    client = Client(home)
    try:
        client.ok("vault.unlock", {"name": "bitwarden", "password": BW_PASSWORD})
        (home / "config.yaml").write_text("model: [unclosed\n")
        refused = client.call("vault.source.set", {"name": "bitwarden", "enabled": False})
        assert refused["error"]["message"].startswith("config.yaml cannot be read")
        (home / "config.yaml").write_text("model:\n  default: fixture-model\n")
        row = _by_name(client.ok("vault.sources"))["bitwarden"]
        assert (row["enabled"], row["unlocked"]) == (True, True)
    finally:
        client.close()
