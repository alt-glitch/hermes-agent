"""Named provider edits on an isolated profile through the real RPC service."""

import json
import os
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import replace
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
    assert store.env().raw["HERMES_PROVIDER_LAB_A51146D3_API_KEY"] == "fixture-private"
    assert backend.fails("endpoints.save", {**request, "api_key": "lost"}) == "conflict"
    assert store.env().raw["HERMES_PROVIDER_LAB_A51146D3_API_KEY"] == "fixture-private"
    row = created["endpoints"][0]
    assert row["has_key"] and not row["active"] and row["models"] == ["one", "two"]
    assert row["api_mode"] == "chat_completions"
    active = backend.ok("endpoints.activate", {"revision": created["revision"], "id": "lab"})
    assert active["endpoints"][0]["active"]
    # A second editor has the same provider open. A stale edit, removal or
    # activation must conflict even though its ID and proposed fields are valid.
    stale = {"revision": created["revision"], "id": "lab"}
    assert backend.fails("endpoints.save", {**request, **stale, "editing": True, "api_key": "lost"}) == "conflict"
    assert backend.fails("endpoints.remove", stale) == "conflict"
    assert backend.fails("endpoints.activate", stale) == "conflict"
    assert store.env().raw["HERMES_PROVIDER_LAB_A51146D3_API_KEY"] == "fixture-private"
    assert backend.ok("endpoints.list") == active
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
    assert "HERMES_PROVIDER_LAB_A51146D3_API_KEY" not in store.env().raw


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


def test_context_rename_keeps_model_scope_and_clear_removes_every_active_pin(
    backend: Client, tmp_path: Path,
) -> None:
    (tmp_path / "config.yaml").write_text("""
model: {provider: 'custom:lab', default: one}
providers:
  lab:
    name: Lab
    model: one
    base_url: http://127.0.0.1:9999/v1
    models:
      one: {context_length: 8192}
      two: {context_length: 12288}
""")
    first = backend.ok("endpoints.list")
    assert first["endpoints"][0]["context_length"] == 8192
    params = {**BASE, "editing": True, "name": "Renamed"}
    renamed = backend.ok("endpoints.save", {**params, "revision": first["revision"]})
    store = ConfigStore(tmp_path)
    doc = store.document()
    assert doc.get(("providers", "lab", "models", "one", "context_length")) == 8192
    assert "context_length" not in doc.get(("providers", "lab"))
    assert "context_length" not in doc.get(("model",))
    updated = backend.ok("endpoints.save", {**params, "revision": renamed["revision"], "context_length": 12000})
    assert store.document().get(("model", "context_length")) == 12000
    backend.ok("endpoints.save", {**params, "revision": updated["revision"], "context_length": 0})
    doc = store.document()
    assert doc.get(("providers", "lab", "models", "one")) == {}
    assert doc.get(("providers", "lab", "models", "two", "context_length")) == 12288
    assert "context_length" not in doc.get(("providers", "lab"))
    assert "context_length" not in doc.get(("model",))


def test_endpoint_credential_changes_invalidate_other_editors_even_when_yaml_did_not_change(
    backend: Client, tmp_path: Path,
) -> None:
    first = backend.ok("endpoints.list")
    created = backend.ok("endpoints.save", {**BASE, "revision": first["revision"], "api_key": "first-key"})
    stale = {**BASE, "editing": True, "revision": created["revision"]}
    store = ConfigStore(tmp_path)
    key = store.document().get(("providers", "lab", "key_env"))
    store.set_secret(key, "changed-in-cli")
    assert backend.fails("endpoints.save", {**stale, "api_key": "stale-key"}) == "conflict"
    assert backend.fails("endpoints.remove", {"id": "lab", "revision": created["revision"]}) == "conflict"
    assert store.env().get(key) == "changed-in-cli"


def test_slug_collisions_use_separate_keys_and_preserve_legacy_names(backend: Client, tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "providers:\n  lab:\n    name: Old\n    model: one\n    base_url: http://127.0.0.1:9999/v1\n"
        "    key_env: HERMES_CUSTOM_LAB_API_KEY\n"
    )
    env = tmp_path / ".env"
    env.write_text("HERMES_CUSTOM_LAB_API_KEY=old-key\n")
    items = backend.ok("endpoints.list")
    items = backend.ok("endpoints.save", {**BASE, "editing": True, "revision": items["revision"], "api_key": "changed"})
    assert "HERMES_CUSTOM_LAB_API_KEY=changed" in env.read_text()
    keys = {}
    for name in ("local_lab", "local-lab"):
        items = backend.ok("endpoints.save", {
            **BASE, "name": name, "id": name, "revision": items["revision"], "api_key": name + "-private",
        })
        store = ConfigStore(tmp_path)
        keys[name] = store.document().get(("providers", name, "key_env"))
        assert store.env().get(keys[name]) == name + "-private"
    assert keys["local_lab"] != keys["local-lab"]
    assert keys["local-lab"] == "HERMES_PROVIDER_LOCAL_LAB_9A3F6B2F_API_KEY"
    backend.ok("endpoints.remove", {"id": "local-lab", "revision": items["revision"]})
    assert ConfigStore(tmp_path).env().get(keys["local_lab"]) == "local_lab-private"


@pytest.mark.parametrize("boundary", ["before", "after", "cleanup"])
def test_interrupted_endpoint_move_reports_what_was_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str,
) -> None:
    from hermes.core.config import store
    from hermes.core.home import Home
    from hermes.rpc import assembly, methods
    from hermes.rpc.handlers import endpoints
    from hermes.rpc.server import Call, Connection, Fail

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    app = assembly.start(Home.at(tmp_path))
    call = Call(Connection(send=lambda _: None), app.services)
    try:
        first = endpoints.list_endpoints(call, methods.Empty())
        create = methods.SaveEndpoint(
            id="lab", model="one", name="My Lab", base_url=BASE["base_url"], revision=first.revision, api_key="old-key",
        )
        saved = endpoints.save(call, create)
        storage = ConfigStore(tmp_path)
        config, env = storage.config_path.read_bytes(), storage.env_path.read_bytes()
        old = storage.document().get(("providers", "lab", "key_env"))
        move = replace(create, base_url="https://other.example/api", editing=True,
                       api_key="new-key", revision=saved.revision)
        write = store.atomic_write

        def interrupted(path: Path, data: bytes | str) -> Path:
            if path == storage.config_path:
                assert storage.env().get(old) == "old-key"
                if boundary == "before":
                    raise OSError("interrupted before config publish")
                if boundary == "after":
                    write(path, data)
                    raise OSError("could not confirm durability after replace")
            if path == storage.env_path and boundary == "cleanup" and storage.config_path.read_bytes() != config:
                raise OSError("could not retire previous key")
            return write(path, data)

        with monkeypatch.context() as edit:
            edit.setattr(store, "atomic_write", interrupted)
            with pytest.raises(Fail) as error:
                endpoints.save(call, move)
        if boundary == "before":
            assert storage.config_path.read_bytes() == config
            assert storage.env_path.read_bytes() == env
        else:
            doc = storage.document()
            assert doc.get(("providers", "lab", "base_url")) == move.base_url
            assert storage.env().get(doc.get(("providers", "lab", "key_env"))) == "new-key"
            assert storage.env().get(old) == "old-key"
            assert "Reload" in str(error.value)
            assert old in str(error.value)
            assert "old-key" not in str(error.value) and "new-key" not in str(error.value)
    finally:
        app.close()


def test_endpoint_restart_after_process_death_between_secret_and_config(tmp_path: Path) -> None:
    storage = ConfigStore(tmp_path)
    initial = Client(tmp_path)
    try:
        first = initial.ok("endpoints.list")
        saved = initial.ok("endpoints.save", {**BASE, "revision": first["revision"], "api_key": "old-key"})
    finally:
        initial.close()
    config = storage.config_path.read_bytes()
    old = storage.document().get(("providers", "lab", "key_env"))
    move = {**BASE, "editing": True, "base_url": "https://other.example/api", "api_key": "new-key"}
    # Kill a disposable interpreter while both locks are held, just before replacing the YAML.
    interrupted = subprocess.run(
        [sys.executable, "-I", "-c", """
import json, os, sys
from pathlib import Path
from hermes.core.config import store
from hermes.core.home import Home
from hermes.rpc import assembly, methods
from hermes.rpc.handlers import endpoints
from hermes.rpc.server import Call, Connection
app = assembly.start(Home.at(Path.cwd()))
call = Call(Connection(send=lambda _: None), app.services)
write = store.atomic_write

def interrupt(path, data):
    if path == Path.cwd() / "config.yaml":
        os._exit(73)
    return write(path, data)

store.atomic_write = interrupt
endpoints.save(call, methods.SaveEndpoint(**json.load(sys.stdin)))
"""],
        cwd=tmp_path, env={**os.environ, "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path)},
        capture_output=True, text=True, timeout=20, input=json.dumps({**move, "revision": saved["revision"]}),
    )
    assert interrupted.returncode == 73, interrupted.stderr
    assert storage.config_path.read_bytes() == config
    assert storage.env().get(old) == "old-key"
    assert "new-key" in storage.env().raw.values()
    restarted = Client(tmp_path)
    try:
        current = restarted.ok("endpoints.list")
        assert current["endpoints"][0]["base_url"] == BASE["base_url"]
        assert restarted.fails("endpoints.save", {**move, "revision": saved["revision"]}) == "conflict"
        assert restarted.fails("endpoints.save", {
            **move, "revision": current["revision"], "api_key": "unrelated",
        }) == "conflict"
        restarted.ok("endpoints.save", {**move, "revision": current["revision"]})
        assert storage.env().get(old) is None
        key = storage.document().get(("providers", "lab", "key_env"))
        assert storage.env().get(key) == "new-key"
        request = RouteRequest(provider="custom:lab", model="one", config=storage.document().data)
        assert resolve(request, storage.env().resolve({})).api_key.reveal() == "new-key"
    finally:
        restarted.close()


def test_config_set_keeps_custom_provider_keys_separate(tmp_path: Path) -> None:
    storage = ConfigStore(tmp_path)
    storage.config_path.write_text(
        "custom_providers:\n"
        "  - {name: lab, base_url: http://127.0.0.1:8888/v1}\n"
        "  - {name: lab, base_url: http://127.0.0.1:8888/other}\n"
    )

    def change(index: int, value: str, *, code: int = 0) -> None:
        result = subprocess.run(
            [sys.executable, "-I", "-m", "hermes.cli", "config", "set", f"custom_providers.{index}.api_key", value],
            cwd=tmp_path, env={**os.environ, "HOME": str(tmp_path), "HERMES_HOME": str(tmp_path)},
            capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == code, result.stderr
        assert value not in result.stdout + result.stderr + storage.document().text

    first = "HERMES_CUSTOM_127_0_0_1_8888_5C7EF3E0_API_KEY"
    second = "HERMES_CUSTOM_127_0_0_1_8888_OTHER_63C1DEDF_API_KEY"
    change(0, "first-private")
    change(1, "second-private")
    assert storage.env().get(first) == "first-private"
    assert storage.env().get(second) == "second-private"
    storage.set(("model",), {"base_url": "http://127.0.0.1:8888/v1", "key_env": first})
    change(0, "rotated-private")
    storage.set(("model", "base_url"), "https://other.example/api")
    before = storage.config_path.read_bytes(), storage.env_path.read_bytes()
    change(0, "refused-private", code=1)
    assert (storage.config_path.read_bytes(), storage.env_path.read_bytes()) == before


def test_endpoint_aliases_clear_legacy_address_and_headers_on_activation(backend: Client, tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text(
        "provider: custom\napi_base: https://previous.example/v1\n"
        "model:\n  default: old\n  default_headers: {Authorization: old-header}\n  api_key_env: OLD_KEY\n"
        "providers:\n  lab:\n    base_url: https://next.example/v1\n    model: one\n"
        "    extra_headers: {X-Lab: next-header}\n"
    )
    first = backend.ok("endpoints.list")
    current = backend.ok("endpoints.activate", {"revision": first["revision"], "id": "lab"})
    stored = ConfigStore(tmp_path).document().data
    assert "api_base" not in stored and "provider" not in stored
    assert stored["model"] == {"provider": "custom:lab", "default": "one"}
    route = resolve(RouteRequest.from_section(stored["model"], config=stored), {})
    assert route.endpoint.url == "https://next.example/v1"
    assert ("X-Lab", "next-header") in route.headers and ("Authorization", "old-header") not in route.headers
    backend.ok("endpoints.remove", {"revision": current["revision"], "id": "lab"})
    assert "previous.example" not in (tmp_path / "config.yaml").read_text()


def test_endpoint_aliases_redact_and_never_copy_handwritten_headers_to_a_new_origin(
    backend: Client, tmp_path: Path,
) -> None:
    path = tmp_path / "config.yaml"
    path.write_text(
        "providers:\n  lab:\n    base_url: https://old.example\n    model: old\n"
        "    apiKey: synthetic-secret\n    default_headers: {X-Test: synthetic-header}\n"
    )
    assert "synthetic-" not in json.dumps(backend.ok("config.get"))
    assert not backend.ok("config.get", {"keys": ["providers.lab.apiKey"]})["values"]
    first = backend.ok("endpoints.list")
    change = {**BASE, "revision": first["revision"], "editing": True}
    assert backend.fails("endpoints.save", change) == "conflict"
    backend.ok("endpoints.save", {**change, "api_key": ""})
    assert "synthetic-" not in path.read_text()
