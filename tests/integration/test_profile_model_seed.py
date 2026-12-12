"""A new profile can run the selected model without importing its neighbors or probing credentials."""

from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.config import yaml
from hermes.core.config.store import ConfigStore
from hermes.model.custom_endpoints import find
from hermes.model.provider_table import catalog

_URL = "http://127.0.0.1:11434/v1"
_OTHER = {"name": "Neighbor", "base_url": _URL + "/other", "api_key": "never-copied"}


@pytest.mark.parametrize(("field", "selector", "address"), [
    ("providers", "lab", "api"),
    ("providers", "custom:lab", "baseUrl"),
    ("custom_providers", "custom:display-name", "base_url"),
])
def test_fresh_profile_inherits_only_the_selected_endpoint_and_keeps_raw_refs(
        tmp_path: Path, field: str, selector: str, address: str) -> None:
    raw = {"name": "${LABEL}", address: "${ADDRESS}", "api_key": "${LAB_TOKEN}"}
    model = {"provider": "${CHOICE}", "default": "synthetic-model"}
    stores = {"lab": raw, "other": _OTHER} if field == "providers" else [raw, _OTHER]
    source = tmp_path / "config.yaml"
    source.write_text(yaml.render({"model": model, field: stores}))
    (tmp_path / ".env").write_text(
        f"CHOICE={selector}\nLABEL='Display Name'\nADDRESS={_URL}\nLAB_TOKEN=resolved-on-use\n")
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "fresh", "share_auth": True})
    folder = tmp_path / "profiles/fresh"
    store = ConfigStore(folder)
    saved = store.user()
    assert saved["model"] == model
    assert saved[field] == ({"lab": raw} if field == "providers" else [raw])
    assert not (folder / "auth.json").exists()
    resolved = find(store.load(lookup=store.env().resolve({}).get).data, selector, frozenset(catalog().providers))
    assert resolved is not None and resolved.base_url == _URL


@pytest.mark.parametrize("provider", ["openrouter", "custom"])
def test_builtin_tuning_is_retained_without_picking_a_similarly_named_endpoint(
        tmp_path: Path, provider: str) -> None:
    tuning = {provider: {"request_timeout_seconds": 150}}
    (tmp_path / "config.yaml").write_text(yaml.render({
        "model": {"provider": provider, "default": "synthetic-model"},
        "providers": {"neighbor": {**_OTHER, "name": "OpenRouter"}, **tuning},
    }))
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "fresh"})
    assert ConfigStore(tmp_path / "profiles/fresh").user()["providers"] == tuning


@pytest.mark.parametrize("legacy", [False, True])
def test_inherit_only_an_unpinned_route_binding_urls_to_the_new_home(
        tmp_path: Path, legacy: bool) -> None:
    launch = tmp_path / "config.yaml"
    endpoint = {"name": "${LABEL}", "base_url": "${ROUTE}", "api_key": "${LAB_TOKEN}"}
    if not legacy:
        endpoint["enabled"] = "${ENABLED}"
    selected = {"custom_providers": [endpoint]} if legacy else {"providers": {"stable": endpoint}}
    launch.write_text(yaml.render({"_config_version": 57, "model": {
        "provider": "${SELECTOR}", "default": "synthetic-model", "api_key": "never-copy",
        "key_env": "OLD", "context_length": 20000}, **selected}))
    (tmp_path / ".env").write_text(
        f"SELECTOR=custom:lab\nLABEL=Lab\nENABLED=true\nROUTE={_URL}\nLAB_TOKEN=launch-secret\n")
    existing = tmp_path / "profiles/other"
    existing.mkdir(parents=True)
    (existing / ".env").write_text("LABEL=Other\nALIAS=Lab\nENABLED=false\n"
                                    "ROUTE=http://127.0.0.1:7777/v1\nLAB_TOKEN=clone-secret\n")
    source = existing / "config.yaml"
    source.write_text(yaml.render({
        "_config_version": 57,
        "model": {"provider": "custom:lab", "key_env": "STALE", "temperature": 0.3},
        "providers": {"stale": {"name": "${ALIAS}", "enabled": False}, "kept": {"timeout": 42}},
        "custom_providers": [{"name": "Lab", "base_url": _URL + "/stale"}],
    }))
    before = launch.read_bytes(), source.read_bytes()
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "clone", "clone_from": "other", "share_auth": True})
    assert (launch.read_bytes(), source.read_bytes()) == before
    folder = tmp_path / "profiles/clone"
    store = ConfigStore(folder)
    saved = store.user()
    assert saved["model"] == {"provider": "custom:lab", "default": "synthetic-model", "temperature": 0.3,
                              "api_key": "${LAB_TOKEN}"}
    assert saved["providers"]["kept"] == {"timeout": 42}
    assert "stale" not in saved["providers"]
    if legacy:
        assert len(saved["custom_providers"]) == 1
        copied = saved["custom_providers"][0]
    else:
        assert saved["custom_providers"] == []
        copied = saved["providers"]["stable"]
        assert copied["enabled"] == "true"
    assert copied["name"] == "Lab" and copied["api_key"] == "${LAB_TOKEN}" and copied["base_url"] == "${ROUTE}"
    effective = store.load(lookup=store.env().resolve({}).get)
    route = find(effective.data, "custom:lab", frozenset(catalog().providers))
    assert route and route.api_key == "clone-secret" and route.base_url == "http://127.0.0.1:7777/v1"
    assert not (folder / "auth.json").exists()


@pytest.mark.parametrize("destination", [_URL, _URL + "/other", ""])
def test_inherited_pin_keeps_the_clone_key_only_for_the_same_resolved_url(
        tmp_path: Path, destination: str) -> None:
    (tmp_path / "config.yaml").write_text(yaml.render({"model": {
        "provider": "custom", "default": "launch-model", "base_url": "${LAUNCH_URL}",
        "key_env": "LAUNCH_KEY", "api_key": "never-copy", "context_length": 20000,
    }}))
    other = tmp_path / "profiles/other"
    other.mkdir(parents=True)
    (other / ".env").write_text(f"LAUNCH_URL={_URL if destination else ''}\nDEST_URL={destination}\n")
    original = {"provider": "custom", "base_url": "${DEST_URL}", "key_env": "DEST_KEY"}
    (other / "config.yaml").write_text(yaml.render({"model": original}))
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "clone", "clone_from": "other"})
        pinned = {**original, "default": "explicit"}
        (other / "config.yaml").write_text(yaml.render({"model": pinned}))
        client.ok("profiles.create", {"name": "pinned", "clone_from": "other"})
    model = ConfigStore(tmp_path / "profiles/clone").user()["model"]
    assert model["default"] == "launch-model" and model["base_url"] == "${LAUNCH_URL}"
    assert "context_length" not in model and "api_key" not in model
    assert model.get("key_env") == ("DEST_KEY" if destination == _URL else None)
    assert ConfigStore(tmp_path / "profiles/pinned").user()["model"] == pinned


@pytest.mark.parametrize(("origin", "destination", "expected"), [
    ("https://lab.example/v1", "https://lab.example:443/v2", "same"),
    ("https://lab.example/v1", "https://other.example/v1", "changed"),
    ("https://lab.example/v1", "", "missing"),
    ("", "https://other.example/v1", "missing"),
    ("invalid", "https://other.example/v1", "missing"),
])
def test_a_dynamic_endpoint_never_moves_its_login_to_a_different_origin(
        tmp_path: Path, origin: str, destination: str, expected: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from hermes.model.credentials import AuthStore
    from hermes.model.routing import NO_KEY, RouteRequest, resolve

    entry = {"api": "${LAB_URL}", "api_key": "private-literal", "key_cmd": "private-command",
             "key_env": "PARENT_ONLY", "extra_headers": {"Auth": "private-header"},
             "extra_body": {"key": "private-data"}}
    (tmp_path / "config.yaml").write_text(yaml.render({
        "model": {"provider": "custom:lab", "default": "demo"}, "providers": {"lab": entry},
    }))
    if origin:
        (tmp_path / ".env").write_text(f"LAB_URL={origin}\n")
    (tmp_path / "auth.json").write_text(json.dumps({"credential_pool": {"custom:lab": [
        {"id": "saved", "source": "manual", "access_token": "private-global"}]}}))
    other = tmp_path / "profiles/other"
    other.mkdir(parents=True)
    (other / "config.yaml").write_text("agent: {}\n")
    (other / ".env").write_text(f"KEEP=local\nLAB_URL={destination}\n" if destination else "KEEP=local\n")
    monkeypatch.setenv("PARENT_ONLY", "private-process")
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "clone", "clone_from": "other", "share_auth": True})
    store = ConfigStore(tmp_path / "profiles/clone")
    if expected == "same":
        assert store.user()["providers"]["lab"] == entry
        return
    assert "private-" not in store.document().text and "PARENT_ONLY" not in store.document().text
    assert store.user()["providers"]["lab"] == {"api": "${LAB_URL}"}
    env = {"PARENT_ONLY": "private-process", "OTHER_API_KEY": "private-vendor",
           "LAB_URL": destination or "https://other.example/v1"}
    config = store.load(lookup=env.get)
    request = RouteRequest.from_section(config.data["model"], config=config.data)
    route = resolve(request, env, auth=AuthStore.at(store.root).read())
    assert route.api_key.reveal() == NO_KEY and not route.quirks.body
    assert ("Auth", "private-header") not in route.headers
    with closing(Client(store.root)) as client:
        result = client.ok("endpoints.list")
        client.ok("endpoints.save", {"id": "second", "name": "Second", "model": "another",
                                     "base_url": "https://second.example/v1", "make_default": True,
                                     "revision": result["revision"], "api_key": "fresh-local"})
    assert "api_key" not in store.user()["model"]


@pytest.mark.parametrize(("bindings", "key"), [
    ("ALIAS=${PARENT_SECRET}\nLAB_TOKEN=prefix-${ALIAS}\n", None),
    ("LAB_TOKEN=${ALIAS:-fallback}\nALIAS=too-late\n", None),
    ("ALIAS=local\nLAB_TOKEN=prefix-${ALIAS}\n", "prefix-local"),
    ("LAB_TOKEN=local\nLAB_TOKEN=${PARENT_SECRET}\n", None),
    ("LAB_TOKEN=${PARENT_SECRET}\nLAB_TOKEN=local\n", "local"),
    ("ALIAS=${PARENT_SECRET}\nLAB_TOKEN=${ALIAS}\nALIAS=local\n", None),
])
def test_clone_uses_only_file_local_aliases_for_a_changed_endpoint(
        tmp_path: Path, bindings: str, key: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.model.routing import NO_KEY, RouteRequest, resolve

    (tmp_path / "config.yaml").write_text(yaml.render({
        "model": {"provider": "custom:lab", "default": "demo"},
        "providers": {"lab": {"base_url": "${LAB_URL}", "api_key": "${LAB_TOKEN}"}},
    }))
    (tmp_path / ".env").write_text("LAB_URL=https://account.example/v1\n")
    other = tmp_path / "profiles/other"
    other.mkdir(parents=True)
    (other / "config.yaml").write_text("agent: {}\n")
    raw = "LAB_URL=https://other.example/v1\n" + bindings
    (other / ".env").write_text(raw)
    inherited = {"PARENT_SECRET": "private-process", "ALIAS": "private-sibling"}
    for name, value in inherited.items():
        monkeypatch.setenv(name, value)
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "clone", "clone_from": "other", "share_auth": True})
    store = ConfigStore(tmp_path / "profiles/clone")
    assert (store.root / ".env").read_text() == raw
    env = {**inherited, **store.env().resolve(inherited)}
    config = store.load(lookup=env.get)
    request = RouteRequest.from_section(config.data["model"], config=config.data)
    assert resolve(request, env).api_key.reveal() == (key or NO_KEY)
