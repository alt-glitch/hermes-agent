"""Local models through the real RPC server: a profile's server answers the page's reads, browses and downloads
from Hugging Face (here a local stand-in, through `HF_ENDPOINT`), keeps models in the machine's directory,
and writes the default model and `local_runtime.enabled` into the profile that asked, in `main`'s keys.
"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from ruamel.yaml import YAML
from tests.integration.local_models_rig import Files
from tests.integration.test_rpc_settings import Client

from hermes.core.home import Home
from hermes.model.local.catalog import LocalModelId
from hermes.rpc import assembly
from hermes.rpc.handlers.local_models import ProfileSettings


@pytest.fixture
def hub() -> Iterator[Files]:
    files = Files()
    files.files["/org/gguf/resolve/main/Small-Q4_K_M.gguf"] = b"g" * 200_000
    try:
        yield files
    finally:
        files.close()


def test_a_profile_browses_downloads_and_deletes_a_model_over_the_wire(tmp_path: Path, hub: Files,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "root"
    profile = root / "profiles" / "work"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text("model:\n  default: other\n  provider: openrouter\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HF_ENDPOINT", hub.url)
    hub.files["/api/models"] = json.dumps([{"id": "org/gguf", "downloads": 1200, "likes": 7,
                                            "lastModified": "2026-11-01", "gated": False}]).encode()
    hub.files["/api/models/org/gguf/tree/main"] = json.dumps([
        {"path": "Small-Q4_K_M.gguf", "size": 200_000}, {"path": "mmproj-F16.gguf", "size": 10}]).encode()
    client = Client(profile)
    try:
        status = client.ok("local_models.status")
        assert status["models"] == [] and status["server"] is None and status["active_model_id"] is None
        assert status["models_dir"] == str(root / "models")
        hardware = client.ok("local_models.hardware")
        assert hardware["ram_total_bytes"] > 0 and hardware["vram_label"].endswith(" GB")
        catalog = client.ok("local_models.catalog")["models"]
        assert [row["id"] for row in catalog][:2] == ["qwen3.8-27b", "qwen4-35b-a3b"]
        assert {row["fit"]["kind"] for row in catalog} <= {"fits", "too-big"}
        hits = client.ok("local_models.search", {"q": "small"})["hits"]
        assert hits == [{"repo": "org/gguf", "downloads": 1200, "likes": 7, "updated": "2026-11-01", "gated": False}]
        assert client.ok("local_models.search", {"q": " "})["hits"] == []
        files = client.ok("local_models.search_files", {"repo": "org/gguf"})["files"]
        assert [(f["label"], f["paths"]) for f in files] == [("Q4_K_M", ["Small-Q4_K_M.gguf"])]
        started = client.ok("local_models.download_browsed", {"repo": "org/gguf", "paths": ["Small-Q4_K_M.gguf"]})
        assert started["model_id"] == "Small-Q4_K_M" and started["job_id"]
        done = client.until("local_models.job", lambda job: job["status"] != "running", {"job_id": started["job_id"]})
        assert done["status"] == "done" and done["transfer"]["done"] == 200_000 and done["transfer"]["rate"] is None
        listed = client.ok("local_models.jobs")["jobs"]
        assert [job["job_id"] for job in listed] == [started["job_id"]]
        assert [m["id"] for m in client.ok("local_models.status")["models"]] == ["Small-Q4_K_M"]
        assert (root / "models" / "Small-Q4_K_M.gguf").stat().st_size == 200_000
        # Without an engine there is nothing to serve: activation fails as main's does, config untouched.
        activation = client.ok("local_models.activate", {"model_id": "Small-Q4_K_M"})
        failed = client.until("local_models.job", lambda job: job["status"] != "running", activation)
        assert failed["status"] == "error"
        assert failed["error"] == "The local server could not start — check the runtime is installed"
        assert YAML(typ="safe").load((profile / "config.yaml").read_text())["model"]["provider"] == "openrouter"
        # The switch is the profile's: off is durable, on is attempted and explained.
        assert client.ok("local_models.server", {"action": "stop"}) == {"ok": True}
        assert YAML(typ="safe").load((profile / "config.yaml").read_text())["local_runtime"]["enabled"] is False
        refused = client.call("local_models.server", {"action": "start"})
        assert refused["error"]["data"]["kind"] == "unsupported"
        assert YAML(typ="safe").load((profile / "config.yaml").read_text())["local_runtime"]["enabled"] is True
        assert not (root / "config.yaml").exists()
        for bad in ("../escape", "", "a/b"):
            assert client.call("local_models.delete", {"model_id": bad})["error"]["data"]["kind"] == "invalid_params"
        assert client.call("local_models.download", {"model_id": "nope"})["error"]["data"]["kind"] == "not_found"
        assert client.call("local_models.job", {"job_id": "nope"})["error"]["data"]["kind"] == "not_found"
        assert client.ok("local_models.delete", {"model_id": "Small-Q4_K_M"}) == {"ok": True}
        assert client.ok("local_models.status")["models"] == []
    finally:
        client.close()


def test_the_default_model_is_written_to_the_asking_profile_in_mains_keys(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "root"
    profile = root / "profiles" / "work"
    profile.mkdir(parents=True)
    (profile / "config.yaml").write_text(
        "model:\n  default: gpt\n  provider: custom\n  base_url: http://127.0.0.1:9/v1\n  api_key: fixture\n")
    monkeypatch.setenv("HOME", str(tmp_path))
    app = assembly.start(Home.at(profile), recover=False)
    try:
        settings = ProfileSettings(app.services)
        assert settings.active_model() is None
        settings.assign(LocalModelId("Qwen3.8-27B-UD-Q4_K_M"))
        settings.set_enabled(True)
        written = YAML(typ="safe").load((profile / "config.yaml").read_text())
        # E18: the profile's own file; the custom endpoint's route goes with the provider change.
        assert written["model"] == {"default": "Qwen3.8-27B-UD-Q4_K_M", "provider": "llamacpp"}
        assert written["local_runtime"] == {"enabled": True}
        assert settings.active_model() == "Qwen3.8-27B-UD-Q4_K_M"
        assert settings.runtime().enabled and settings.runtime().backend == "auto"
        assert not (root / "config.yaml").exists()
    finally:
        app.close()
