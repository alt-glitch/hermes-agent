"""Saved MoA slots keep their own private settings through reordering and reject stale edits."""

import json
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.core.config.store import ConfigStore


def test_named_presets_preserve_defaults_and_restore_after_deletion(tmp_path: Path) -> None:
    client = Client(tmp_path)
    try:
        revision = client.ok("config.get")["revision"]
        model = {"provider": "test", "model": "reference"}
        edit = {
            "revision": revision,
            "name": "manual",
            "make_default": True,
            "references": [model],
            "aggregator": {**model, "model": "aggregator"},
        }
        client.ok("models.preset", edit)
        created = client.ok("config.get")
        moa = created["values"]["moa"]
        assert set(moa["presets"]) == {"default", "manual"}
        assert moa["default_preset"] == "manual"
        assert client.fails("models.preset", edit) == "conflict"
        delete = {"revision": created["revision"], "name": "manual", "remove": True}
        client.ok("models.preset", delete)
        restored = client.ok("config.get")
        assert restored["values"]["moa"]["default_preset"] == "default"
        assert (
            client.fails("models.preset", {**delete, "revision": restored["revision"], "name": "default"}) == "conflict"
        )
    finally:
        client.close()


def test_preset_revision_binds_private_fields_to_original_route(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("""moa:
  presets:
    default:
      reference_models:
        - {provider: test, model: a, api_key: synthetic-alpha}
        - {provider: test, model: b, api_key: synthetic-beta}
""")
    client = Client(tmp_path)
    try:
        snapshot = client.ok("config.get")
        assert "synthetic-" not in json.dumps(snapshot)
        edit = {
            "revision": snapshot["revision"],
            "name": "default",
            "aggregator": {"provider": "test", "model": "agg"},
            "references": [
                {"original": 1, "provider": "test", "model": "b", "reasoning_effort": "low"},
                {"original": 0, "provider": "other", "model": "c"},
            ],
        }
        assert (
            client.fails("models.preset", {**edit, "aggregator": {"provider": "moa", "model": "loop"}})
            == "invalid_params"
        )
        client.ok("models.preset", edit)
        saved = ConfigStore(tmp_path).document().get(("moa", "presets", "default", "reference_models"))
        assert saved[0]["api_key"] == "synthetic-beta" and "api_key" not in saved[1]
        assert saved[0]["reasoning_effort"] == "low"
    finally:
        client.close()


def test_context_edits_keep_legacy_model_and_provider_switch_clears_endpoint_aliases(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "model: existing-model\nprovider: custom\napi_base: http://127.0.0.1:1/v1\ncontext_length: 8192\n"
    )
    client = Client(tmp_path)
    try:
        client.ok("config.set", {"changes": {"model.context_length": 16384}})
        saved = client.ok("config.get")["values"]["model"]
        assert saved["default"] == "existing-model" and saved["context_length"] == 16384
        client.ok("models.set_default", {"choice": {"provider": "anthropic", "model": "fixture"}})
        changed = client.ok("config.get")["values"]["model"]
        assert changed["context_length"] == 16384 and not changed.get("base_url")
        assert "127.0.0.1" not in config.read_text()
        client.ok("config.set", {"changes": {"model.context_length": None}})
        assert not client.ok("config.get")["values"]["model"].get("context_length")
    finally:
        client.close()


def test_fallbacks_keep_private_routes_through_reorder_and_refuse_stale_indexes(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("""fallback_providers:
  - {provider: same, model: same, api_key: sample-first}
  - {provider: same, model: same, api_key: sample-second, extra_headers: {Authorization: sample-header}}
  - {provider: openai, model: same, base_url: http://127.0.0.1:9, key_env: SAMPLE_KEY, api_mode: chat_completions}
  - legacy/string
timezone: UTC
""")
    client = Client(tmp_path)
    try:
        view = client.ok("config.get")
        assert "sample-" not in json.dumps(view)
        assert "sample-" not in json.dumps(
            client.ok("config.get", {"keys": ["fallback_providers.1.extra_headers.Authorization"]})
        )
        edit = {
            "revision": view["revision"],
            "entries": [
                {"original": 1},
                {"original": 0},
                {"original": 2, "choice": {"provider": "openai", "model": "next"}},
                {"original": 3},
                {"choice": {"provider": "new", "model": "added"}},
            ],
        }
        original = path.read_bytes()
        for entries in [
            [{"original": 1}, {"original": 1}],
            [{"original": -1}],
            [{"original": 4}],
            [{}],
            [{"original": 2, "choice": {"provider": "other", "model": " "}}],
        ]:
            assert client.fails("models.fallbacks", {**edit, "entries": entries}) == "invalid_params"
            assert path.read_bytes() == original
        reply = client.ok("models.fallbacks", edit)
        assert reply["revision"] == client.ok("config.get")["revision"]
        saved = ConfigStore(tmp_path).document().get(("fallback_providers",))
        assert [saved[index]["api_key"] for index in (0, 1)] == ["sample-second", "sample-first"]
        assert saved[0]["extra_headers"] == {"Authorization": "sample-header"}
        assert saved[2] == {
            "provider": "openai",
            "model": "next",
            "base_url": "http://127.0.0.1:9",
            "key_env": "SAMPLE_KEY",
            "api_mode": "chat_completions",
        }
        assert saved[3:] == ["legacy/string", {"provider": "new", "model": "added"}]
        current = path.read_bytes()
        assert client.fails("models.fallbacks", edit) == "conflict"
        assert path.read_bytes() == current
    finally:
        client.close()

    client = Client(tmp_path)
    try:
        change = {"provider": "other", "model": "different"}
        client.ok(
            "models.fallbacks",
            {
                "revision": reply["revision"],
                "entries": [{"original": 0, "choice": change}, {"original": 2, "choice": change}],
            },
        )
        stored = ConfigStore(tmp_path).document()
        assert stored.get(("fallback_providers",)) == [change, change]
        assert stored.get(("timezone",)) == "UTC"
    finally:
        client.close()


def test_auxiliary_pin_notice_follows_the_route_and_skips_local_slots(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("""model: {provider: openrouter, default: main-model}
auxiliary:
  vision: {provider: alibaba, model: one, base_url: https://paid.example/v1/}
  compression: {provider: OPENROUTER}
  review: {provider: main}
  mcp: {provider: custom, base_url: http://10.10.10.2}
  approval: {provider: custom, base_url: 'http://[::1]:9000'}
  triage_specifier: {provider: custom, base_url: http://100.90.1.2}
  title_generation: {provider: custom, base_url: http://ollama:11434}
  voice_chat: {provider: custom, base_url: http://host.docker.internal}
  curator: {provider: auto}
""")
    client = Client(tmp_path)
    try:

        def pending() -> dict[str, str]:
            return client.ok("config.get")["auxiliary_pins"]

        original = pending()
        assert set(original) == {"vision"} and "paid.example" not in json.dumps(original)
        assert not client.ok("config.get", {"keys": ["model"]})["auxiliary_pins"]
        client.ok("config.set", {"changes": {"auxiliary.vision.base_url": "https://paid.example/v1"}})
        assert pending() == original
        client.ok("config.set", {"changes": {"auxiliary.vision.base_url": "https://second.example/v1"}})
        moved = pending()
        assert moved != original
        client.ok("config.set", {"changes": {"auxiliary.vision.model": "two"}})
        edited = pending()
        assert edited != moved
        client.ok("config.set", {"changes": {"model.provider": "deepseek"}})
        switched = pending()
        assert switched["vision"] != edited["vision"] and set(switched) == {"vision", "compression"}
        client.ok("config.set", {"changes": {"model.provider": "alibaba"}})
        assert set(pending()) == {"compression"}
    finally:
        client.close()
