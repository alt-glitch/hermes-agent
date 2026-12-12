"""Opening or revisiting desktop setup checks the effective route without opening a chat."""

import base64
import json
import time
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.units import epoch_seconds
from hermes.model.credentials import AuthStore
from hermes.model.credentials.login import free_tier
from hermes.model.credentials.oauth import Places, TokenReply, TokenRequest


def test_setup_checks_the_configured_route_and_chain_without_echoing_credentials(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    secrets = tmp_path / ".env"
    primary = "model: {provider: deepseek, default: explicit}\n"
    config.write_text(primary)
    secrets.write_text("OPENAI_API_KEY=synthetic-unrelated\n")
    client = Client(tmp_path)
    try:
        assert client.ok("setup.runtime_check") == {"choice": None}
        config.write_text(primary + """fallback_providers:
  - {provider: custom, model: invalid, base_url: synthetic-broken-url}
  - {provider: custom, model: backup, base_url: 'http://127.0.0.1:1/v1', api_key: synthetic-fallback}
""")
        before = config.read_bytes()
        selected = client.ok("setup.runtime_check")
        assert selected == {"choice": {"provider": "custom", "model": "backup"}}
        assert "synthetic" not in json.dumps(selected)
        secrets.write_text("DEEPSEEK_API_KEY=synthetic-rerun\n")
        assert client.ok("setup.runtime_check") == {"choice": {"provider": "deepseek", "model": "explicit"}}
        assert config.read_bytes() == before
        assert secrets.read_text() == "DEEPSEEK_API_KEY=synthetic-rerun\n"
        assert not client.ok("sessions.list")["sessions"]
        assert not client.events
    finally:
        client.close()


def test_setup_never_returns_expanded_secret_or_invalid_endpoint(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("model: {provider: custom, default: known, base_url: '${PRIVATE_URL}'}\n")
    env = tmp_path / ".env"
    env.write_text("PRIVATE_URL=not-a-url-with-synthetic-secret\n")
    client = Client(tmp_path)
    try:
        assert client.ok("setup.runtime_check") == {"choice": None}
        env.write_text("PRIVATE_URL=http://127.0.0.1:1/v1\n")
        assert client.ok("setup.runtime_check") == {"choice": {"provider": "custom", "model": "known"}}
        assert "PRIVATE_URL" in config.read_text()
        config.write_text("model: {provider: custom, default: '${PRIVATE_NAME}', base_url: '${PRIVATE_URL}'}\n")
        env.write_text("PRIVATE_URL=http://127.0.0.1:1/v1\nPRIVATE_NAME=synthetic-custom-model\n")
        assert client.ok("setup.runtime_check") == {"choice": {"provider": "custom", "model": ""}}
    finally:
        client.close()


def test_setup_rechecks_an_offline_welcome_claim_after_an_interrupted_exchange(tmp_path: Path) -> None:
    home = tmp_path / "profile"
    home.mkdir()
    (home / "config.yaml").write_text("model: {provider: nous, default: nous/welcome}\n")
    store = AuthStore.at(home)
    portal = "http://127.0.0.1:1"
    places = Places(home, tmp_path / "account", {"HERMES_PORTAL_BASE_URL": portal})
    vendor = free_tier.Client("test")
    requests: list[str] = []
    now = epoch_seconds(time.time())
    claims = {"exp": int(now + 900), "iat": int(now), "scope": "inference:invoke", "account_tier": "anonymous"}
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    token = f"e30.{payload}.scripted"

    def script(request: TokenRequest) -> TokenReply:
        requests.append(request.url)
        if len(requests) == 1:
            assert request.url == f"{portal}/api/anonymous/create"
            return TokenReply(201, b'{"token":"anon_scripted","user_id":"offline"}')
        assert request.url == f"{portal}/api/anonymous/token"
        assert json.loads(request.body)["token"] == "anon_scripted"
        if len(requests) == 2:
            raise TimeoutError
        return TokenReply(200, json.dumps({"access_token": token, "expires_in": 900}).encode())

    client = Client(home)
    try:
        assert client.ok("setup.runtime_check") == {"choice": None}
        state = free_tier.claim(store, places, script, vendor, now=now)
        with pytest.raises(free_tier.Refused) as error:
            free_tier.exchange(script, portal, str(state["anon_token"]), vendor, {})
        assert error.value.code == free_tier.UNREACHABLE
        assert client.ok("setup.runtime_check") == {"choice": None}
        assert free_tier.claim(store, places, script, vendor, now=now) == state
        exchanged = free_tier.exchange(script, portal, str(state["anon_token"]), vendor, {})
        store.transact(lambda doc: free_tier.apply_exchange(doc["providers"]["nous"], exchanged, {}, now))
        assert client.ok("setup.runtime_check") == {"choice": {"model": "nous/welcome", "provider": "nous"}}
        assert not client.ok("sessions.list")["sessions"]
        # The root trial is shared at runtime but it is not another agent's setup.
        other = home / "profiles" / "separate"
        other.mkdir(parents=True)
        (other / "config.yaml").write_bytes((home / "config.yaml").read_bytes())
        assert AuthStore.at(other).read().borrows("nous")
        named = Client(other)
        try:
            assert named.ok("setup.runtime_check") == {"choice": None}
        finally:
            named.close()
        with (home / "config.yaml").open("a") as stream:
            stream.write("nous: {guest: false}\n")
        assert client.ok("setup.runtime_check") == {"choice": None}
        assert len(requests) == 3
    finally:
        client.close()


@pytest.mark.parametrize("bound", ["valid", "wrong-host", "dead", "removed-env"])
def test_setup_and_chat_agree_on_saved_openrouter_credentials_without_a_provider_pin(
        tmp_path: Path, bound: str) -> None:
    from hermes.core.home import Home
    from hermes.model import RouteRequest, resolve
    from hermes.services.setup.first_run import provider_configured

    row = {"id": "saved", "source": "manual", "auth_type": "api_key", "access_token": "synthetic-paid"}
    if bound == "wrong-host":
        row["base_url"] = "https://elsewhere.invalid/v1"
    elif bound == "dead":
        row["last_status"] = "dead"
    elif bound == "removed-env":
        row["source"] = "env:OPENROUTER_API_KEY"
    path = tmp_path / "auth.json"
    doc = json.dumps({"credential_pool": {"openrouter": [row]}})
    path.write_text(doc)
    (tmp_path / "config.yaml").write_text("model: {provider: auto, default: model-id}\n")
    available = bound == "valid"
    assert provider_configured(Home.at(tmp_path), {}) is available
    client = Client(tmp_path)
    try:
        expected = {"provider": "openrouter", "model": "model-id"} if available else None
        assert client.ok("setup.runtime_check") == {"choice": expected}
        assert not client.ok("sessions.list")["sessions"]
    finally:
        client.close()
    assert path.read_text() == doc
    snapshot = AuthStore.at(tmp_path).read()
    other = resolve(RouteRequest(model="chosen"), {"OPENAI_API_KEY": "other-synthetic"}, auth=snapshot)
    assert other.api_key.reveal() == ("synthetic-paid" if available else "other-synthetic")
