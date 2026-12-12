"""Desktop profile actions through the same local server the CLI can reopen."""

import json
import os
import tarfile
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    home = tmp_path / ".hermes"
    home.mkdir()
    return home


def test_profile_identity_created_and_edited_across_restart(root: Path) -> None:
    first = Client(root)
    try:
        agent = first.ok("profiles.create", {"name": "scout", "display_name": "Pathfinder", "soul": "Scout",
                                             "description": "Maps the terrain."})
        assert agent["display_name"] == "Pathfinder"
        assert agent["description"] == "Maps the terrain."
        folder = root / "profiles" / "scout"
        meta = folder / "profile.yaml"
        with meta.open("a") as write:
            write.write("source: private  # untouched\n")
        saved = first.ok("profiles.update", {"name": "scout", "description": "Reports findings."})
        assert saved["display_name"] == "Pathfinder"
        assert "source: private  # untouched" in meta.read_text()
        assert first.ok("profiles.update", {"name": "default", "display_name": "Workbench"})["name"] == "default"
        ref = {"name": "scout"}
        original = first.ok("profiles.get_soul", ref)
        assert original["content"] == "Scout"
        update = {**ref, "content": "🗺️\n", "revision": original["revision"]}
        revised = first.ok("profiles.set_soul", update)
        assert first.fails("profiles.set_soul", {**update, "content": "stale"}) == "conflict"
        assert (folder / "SOUL.md").read_text() == "🗺️\n"
        assert first.fails("profiles.get_soul", {"name": "gone"}) == "not_found"
        assert first.fails("profiles.get_soul", {"name": ".."}) == "invalid_params"
        first.ok("profiles.create", {"name": "twin", "clone_from": "scout", "soul": "Other"})
        assert (folder / "SOUL.md").read_text() == "🗺️\n"
    finally:
        first.close()
    next_client = Client(root)
    try:
        assert next_client.ok("profiles.get_soul", ref) == revised
        assert next_client.ok("profiles.get_soul", {"name": "twin"})["content"] == "Other"
        profiles = next_client.ok("profiles.list")["profiles"]
        assert profiles[0]["display_name"] == "Workbench"
        assert profiles[1]["description"] == "Reports findings."
    finally:
        next_client.close()


def test_portable_profile_carries_the_interface_and_skills_but_no_login(root: Path, tmp_path: Path) -> None:
    client = Client(root)
    try:
        client.ok("profiles.create", {"name": "guide", "soul": "Hello"})
        source = root / "profiles" / "guide"
        (source / ".env").write_text("PRIVATE=credential")
        (source / "auth.json").write_text("{}")
        (source / "skills" / "route").mkdir()
        (source / "skills" / "route" / "SKILL.md").write_text("Directions")
        if os.name != "nt":
            (source / "desktop.json").symlink_to(source / "SOUL.md")
        appearance = {"mode": "dark", "skin": "violet", "profile_color": "#6255ff",
                      "layout_tree": {"type": "group", "panes": ["chat"]}, "themes": {"violet": {"name": "violet"}}}
        output = tmp_path / "new archive.tgz"
        action = {"name": "guide", "destination": str(output), "desktop": appearance}
        assert client.fails("profiles.export", {**action, "destination": str(source / "SOUL.md")}) == "invalid_params"
        archive = client.ok("profiles.export", action)
        assert archive == {"archive": str(output)}
        assert (source / "SOUL.md").read_text() == "Hello"
        with tarfile.open(output) as bundle:
            assert "guide/auth.json" not in bundle.getnames()
            assert "guide/.env" not in bundle.getnames()
            overlay = bundle.extractfile("guide/desktop.json")
            assert overlay is not None
            assert json.load(overlay)["profileColor"] == "#6255ff"
        assert client.fails("profiles.import", archive) == "conflict"
        imported = client.ok("profiles.import", {**archive, "name": "explorer"})
        assert imported == {"name": "explorer", "desktop": appearance}
        folder = root / "profiles" / "explorer"
        assert (folder / "skills/route/SKILL.md").read_text() == "Directions"
        assert not (folder / ".env").exists()
        assert not (folder / "auth.json").exists()
        assert (source / ".env").read_text() == "PRIVATE=credential"
        assert client.fails("profiles.import", {**archive, "name": "default"}) == "conflict"
        output.write_bytes(b"malformed archive")
        assert client.fails("profiles.import", {**archive, "name": "broken"}) == "invalid_params"
        assert not (root / "profiles/broken").exists()
        assert not (root / "active_profile").exists()
    finally:
        client.close()


def test_default_profile_transfer_keeps_config_readable_when_export_masks_a_yaml_scalar(root: Path,
                                                                                       tmp_path: Path) -> None:
    from hermes.core.config import yaml

    original = "model:\n  default: trial\n  api_key: sk-proj-abcdefghijklmnopqrstuvwx1234 # private\n"
    notes = "notes: |\n  ***\nquoted: '***'\n"
    (root / "config.yaml").write_text(original + notes)
    client = Client(root)
    try:
        output = tmp_path / "default.tar.gz"
        action = {"name": "default", "destination": str(output),
                  "desktop": {"mode": "system", "skin": "nous", "profile_color": None,
                              "layout_tree": None, "themes": {}}}
        archive = client.ok("profiles.export", action)
        with tarfile.open(output) as bundle:
            config = bundle.extractfile("default/config.yaml")
            assert config is not None
            assert b"api_key: *** # private" in config.read()
        assert client.fails("profiles.import", archive) == "conflict"
        client.ok("profiles.import", {**archive, "name": "transferred"})
        text = (root / "profiles/transferred/config.yaml").read_text()
        assert yaml.parse(text)["model"] == {"default": "trial", "api_key": ""}
        assert "# private" in text and text.endswith(notes)
        assert (root / "config.yaml").read_text() == original + notes
    finally:
        client.close()
