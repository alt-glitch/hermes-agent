"""A plugin model provider on the desktop's Accounts page (plugin API 1.6), through the RPC app.

`main`'s google-ai-ultra had an accounts card (`ProviderProfile.account_status`, `start_pkce_login`,
`disconnect_account`): the card shows whether it is signed in, "Sign in" runs the plugin's loopback sign-in with
the browser coming back to this machine, and "Disconnect" revokes through the plugin and removes the rows.
"""

import json
import re
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from tests.e2e.test_plugins_provider_accounts import CODE, MANIFEST
from tests.integration.test_rpc_settings import Client


@pytest.fixture(autouse=True)
def user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    for key in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        monkeypatch.delenv(key, raising=False)


def card(client: Client) -> dict[str, object]:
    return next(a for a in client.ok("providers.accounts")["accounts"] if a["id"] == "acctprov")


def test_the_plugins_card_signs_in_through_the_loopback_and_disconnects_through_the_plugin(tmp_path: Path) -> None:
    home = tmp_path / "home"
    plugin = home / "plugins" / "acctprov"
    plugin.mkdir(parents=True)
    (plugin / "plugin.toml").write_text(MANIFEST)
    (plugin / "prov.py").write_text(CODE)
    client = Client(home)
    try:
        assert card(client) == {
            "id": "acctprov", "name": "Account provider", "flow": "pkce", "logged_in": False, "free_tier": False,
            "disconnectable": True, "disconnect_command": None, "disconnect_hint": None,
            "cli_command": "hermes auth add acctprov", "docs_url": None}

        attempt = client.ok("providers.login", {"id": "acctprov"})["attempt"]
        step = client.until("providers.poll", lambda p: p["step"]["kind"] == "browser", {"attempt": attempt})["step"]
        redirect = parse_qs(urlsplit(step["url"]).query)["redirect_uri"][0]
        assert re.fullmatch(r"http://127\.0\.0\.1:\d+/oauth2callback", redirect)
        with urllib.request.urlopen(f"{redirect}?code=dana&state=state-1", timeout=30) as page:
            assert page.status == 200
        done = client.until("providers.poll", lambda p: p["step"]["kind"] in ("done", "failure"), {"attempt": attempt})
        assert done["step"]["kind"] == "done", done
        assert card(client)["logged_in"] is True
        rows = json.loads((home / "auth.json").read_text())["credential_pool"]["acctprov"]
        assert [r["access_token"] for r in rows] == ["tok-dana"]

        after = client.ok("providers.disconnect", {"id": "acctprov"})
        assert next(a for a in after["accounts"] if a["id"] == "acctprov")["logged_in"] is False
        assert json.loads((home / "auth.json").read_text())["credential_pool"]["acctprov"] == []
        log = (home / "plugin-data" / "acctprov" / "signed-out.jsonl").read_text().splitlines()
        assert [json.loads(line) for line in log] == [{"revoke": True, "account": "", "ids": [rows[0]["id"]]}]
        assert client.fails("providers.disconnect", {"id": "acctprov"}) == "conflict"
    finally:
        client.close()
