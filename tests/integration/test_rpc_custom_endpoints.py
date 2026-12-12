"""Named provider edits on an isolated profile through the real RPC service."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.config.store import ConfigStore
from hermes.model import RouteRequest, resolve
from hermes.model.credentials import AuthStore


@pytest.fixture
def backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Client]:
    monkeypatch.setenv("HOME", str(tmp_path))
    client = Client(tmp_path)
    try:
        yield client
    finally:
        client.close()


BASE = {"id": "lab", "name": "My Lab", "model": "one", "base_url": "http://127.0.0.1:9999/v1"}


def test_endpoint_create_edit_activate_remove_and_reject_stale_revision(backend: Client, tmp_path: Path) -> None:
    store = ConfigStore(tmp_path)
    first = backend.ok("endpoints.list")
    assert first["endpoints"] == []
    request = {**BASE, "revision": first["revision"], "api_key": "fixture-private", "models": ["one", "two"],
               "api_mode": "chat_completions", "context_length": 32000}
    assert backend.fails("endpoints.save", {**request, "base_url": "bad"}) == "invalid_params"
    assert backend.fails("endpoints.save", {**request, "api_key": "bad\nline"}) == "invalid_params"
    created = backend.ok("endpoints.save", request)
    assert "fixture-private" not in json.dumps(created) and "fixture-private" not in store.document().text
    assert store.env().raw["HERMES_CUSTOM_LAB_API_KEY"] == "fixture-private"
    assert backend.fails("endpoints.save", {**request, "api_key": "lost"}) == "conflict"
    assert store.env().raw["HERMES_CUSTOM_LAB_API_KEY"] == "fixture-private"
    row = created["endpoints"][0]
    assert row["has_key"] and not row["active"] and row["models"] == ["one", "two"]
    assert row["api_mode"] == "chat_completions"
    active = backend.ok("endpoints.activate", {"revision": created["revision"], "id": "lab"})
    assert active["endpoints"][0]["active"]
    assert store.document().get(("model", "context_length")) == 32000
    edit = {**BASE, "editing": True, "revision": active["revision"], "name": "Other name", "context_length": None}
    saved = backend.ok("endpoints.save", edit)
    assert saved["endpoints"][0]["has_key"] and saved["endpoints"][0]["active"]
    config = store.document().data
    assert config["model"] == {"provider": "custom:lab", "default": "one"}
    assert config["providers"]["lab"]["models"] == {"one": {}, "two": {}}
    route = resolve(RouteRequest(provider="custom:lab", model="one", config=config), store.env().resolve({}))
    assert route.api_key.reveal() == "fixture-private"
    deleted = backend.ok("endpoints.remove", {"id": "lab", "revision": saved["revision"]})
    assert deleted["endpoints"] == []
    assert "provider" not in store.document().data["model"]
    assert "HERMES_CUSTOM_LAB_API_KEY" not in store.env().raw


def test_endpoint_edit_preserves_literal_keys_and_blocks_cross_origin_secrets(backend: Client, tmp_path: Path) -> None:
    key = "Local-127.0.0.1:8283"
    env = tmp_path / ".env"
    env.write_text("LAB_TOKEN=original-value\n")
    config = tmp_path / "config.yaml"
    config.write_text(
        "providers:\n  " + key + ":\n    name: Host\n    url: https://old.example/v1\n    default_model: existing\n"
        "    key_env: LAB_TOKEN\n    extra_headers: {X-Test: fixture-header}\n    models:\n"
        "      existing:\n        max_tokens: 42  # keep the tuning\n"
    )
    pools = {"custom:" + key.lower(): [{"id": "old", "source": "manual", "access_token": "old-auth"}]}
    (tmp_path / "auth.json").write_text(json.dumps({"credential_pool": pools}))
    first = backend.ok("endpoints.list")
    item = first["endpoints"][0]
    assert item["id"] == key and item["model"] == "existing"
    assert "fixture-header" not in json.dumps(item)
    change = {**BASE, "id": key, "editing": True, "revision": first["revision"],
              "base_url": "https://other.example/api"}
    original = config.read_bytes()
    assert backend.fails("endpoints.save", change) == "conflict"
    assert config.read_bytes() == original
    backend.ok("endpoints.save", {**change, "api_key": "replacement-value"})
    doc = ConfigStore(tmp_path).document()
    entry = doc.data["providers"][key]
    assert entry["models"]["existing"]["max_tokens"] == 42 and "# keep the tuning" in doc.text
    assert "extra_headers" not in entry and "url" not in entry and "replacement-value" not in doc.text
    assert "LAB_TOKEN=original-value" in env.read_text()
    auth = AuthStore.at(tmp_path).read()
    assert auth.rows("custom:" + key.lower())[0].base_url == "https://old.example/v1"
    request = RouteRequest(provider="custom:" + key.lower(), model="one", config=doc.data)
    assert resolve(request, ConfigStore(tmp_path).env().resolve({}), auth=auth).api_key.reveal() == "replacement-value"


def test_legacy_and_shared_endpoint_keys_survive_removal(backend: Client, tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "custom_providers:\n  - name: Lab\n    base_url: http://localhost:9090\n    model: old\n"
        "    key_env: HERMES_CUSTOM_LAB_API_KEY\n"
        "model:\n  provider: custom\n  base_url: http://localhost:9090\n  default: old\n"
        "another:\n  api_key: ${HERMES_CUSTOM_LAB_API_KEY}\n"
    )
    env = tmp_path / ".env"
    env.write_text("HERMES_CUSTOM_LAB_API_KEY=shared-value\n")
    first = backend.ok("endpoints.list")
    assert first["endpoints"][0]["active"]
    change = {**BASE, "base_url": "http://localhost:9090", "editing": True, "revision": first["revision"]}
    assert backend.fails("endpoints.save", {**change, "api_key": "new-value"}) == "conflict"
    saved = backend.ok("endpoints.save", change)
    assert len(saved["endpoints"]) == 1
    assert "custom:lab" in config.read_text()
    backend.ok("endpoints.remove", {"revision": saved["revision"], "id": "lab"})
    assert "shared-value" in env.read_text()

