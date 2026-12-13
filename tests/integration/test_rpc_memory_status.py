"""`memory.status`: the saved external memory provider and whether this build can run it.

External memory providers are not part of v1.0 (SPEC-v1 section 6, decision 10) unless a plugin here provides
one: a profile `main` configured for honcho keeps its setting and its provider block untouched, reads as
`not_in_version` (the desktop says so and that built-in memory is used), and editing other memory settings
never rewrites it. A provider a plugin provides reads as main's status does (`ready` when it answers).
"""

from pathlib import Path

import pytest
from tests.integration.test_plugin_memory import install
from tests.integration.test_rpc_settings import Client

HONCHO = """memory:
  provider: honcho
  memory_enabled: true
  honcho:
    workspace: invented-workspace
    peer_name: invented-peer
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


def test_a_left_out_provider_reads_not_in_version_and_its_settings_survive_edits(home: Path) -> None:
    (home / "config.yaml").write_text(HONCHO)
    client = Client(home)
    try:
        assert client.ok("memory.status") == {"active": "honcho",
                                              "providers": [{"name": "honcho", "status": "not_in_version"}]}
        snapshot = client.ok("config.get")
        client.ok("config.set", {"changes": {"memory.memory_enabled": False}, "revision": snapshot["revision"]})
        assert client.ok("memory.status")["active"] == "honcho"
    finally:
        client.close()
    text = (home / "config.yaml").read_text()
    assert "provider: honcho" in text
    assert "workspace: invented-workspace" in text and "peer_name: invented-peer" in text
    assert "memory_enabled: false" in text


@pytest.mark.parametrize("saved", ["", "builtin", "Built-in", "none", "default"])
def test_built_in_names_mean_no_external_provider(home: Path, saved: str) -> None:
    (home / "config.yaml").write_text(f"memory:\n  provider: '{saved}'\n")
    client = Client(home)
    try:
        assert client.ok("memory.status") == {"active": "", "providers": []}
    finally:
        client.close()


def test_a_provider_a_plugin_provides_is_asked_and_ready(home: Path) -> None:
    install(home)
    (home / "config.yaml").write_text("plugins:\n  enabled: [local-notes]\nmemory:\n  provider: notebook\n")
    client = Client(home)
    try:
        assert client.ok("memory.status") == {"active": "notebook",
                                              "providers": [{"name": "notebook", "status": "ready"}]}
    finally:
        client.close()


def test_an_installed_provider_that_is_not_saved_is_offered_but_not_asked(home: Path) -> None:
    observed = install(home)
    (home / "config.yaml").write_text("plugins:\n  enabled: [local-notes]\n")
    client = Client(home)
    try:
        assert client.ok("memory.status") == {"active": "",
                                              "providers": [{"name": "notebook", "status": "installed"}]}
    finally:
        client.close()
    assert not observed.exists()


def test_a_turned_off_provider_plugin_reads_disabled(home: Path) -> None:
    install(home)
    (home / "config.yaml").write_text("memory:\n  provider: notebook\n")
    client = Client(home)
    try:
        assert client.ok("memory.status") == {"active": "notebook",
                                              "providers": [{"name": "notebook", "status": "disabled"}]}
    finally:
        client.close()
