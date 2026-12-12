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
