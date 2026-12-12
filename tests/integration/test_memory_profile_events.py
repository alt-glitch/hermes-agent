"""A selected memory plugin hears only the profile whose publication actually completed."""

import os
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_cli_profile_verbs import HERMES
from tests.integration.test_plugin_memory import CONFIG, MANIFEST, install
from tests.integration.test_profile_ownership import _mark
from tests.integration.test_rpc_settings import Client

EVENTS = """
from pathlib import Path
from hermes_plugin.memory import MemoryProvider


def open_notes(plugin):
    def log(*parts):
        with (plugin.data_dir / "observed").open("a") as stream:
            print(*parts, file=stream)

    class Notes(MemoryProvider):
        name = "notebook"

        def configure(self, settings):
            self.flavor = settings["flavor"]

        def initialize(self, session_id, **kwargs):
            log("unexpected session")

        def is_available(self):
            log("unexpected probe")
            return True

        def on_profile_created(self, profile_name, hermes_home):
            log("created", profile_name, plugin.profile, self.flavor, Path(hermes_home).name,
                plugin.secret("NOTES_KEY"), plugin.secret("MISSING_KEY"))
            raise SystemExit("private lifecycle failure")

        def on_profile_renamed(self, old_name, new_name, hermes_home):
            log("renamed", old_name, new_name, plugin.profile, Path(hermes_home).name,
                plugin.secret("NOTES_KEY"), plugin.secret("MISSING_KEY"))

        def shutdown(self):
            log("closed")
    return Notes()
"""


def _fixture(root: Path, config: str = CONFIG) -> Path:
    profile = root / "profiles/source"
    observed = install(profile, EVENTS)
    manifest = MANIFEST.replace("api = 1", 'api = 1\nsecrets = ["NOTES_KEY", "MISSING_KEY"]')
    (profile / "plugins/local-notes/plugin.toml").write_text(manifest)
    (profile / "config.yaml").write_text(config)
    (profile / ".env").write_text("NOTES_KEY=own\n")
    (root / ".env").write_text("NOTES_KEY=launch\nMISSING_KEY=launch-only\n")
    return observed


def _read(home: Path) -> list[str]:
    return (home / "plugin-data/local-notes/observed").read_text().splitlines()


@pytest.mark.parametrize("surface", ["rpc", "cli"])
def test_creation_and_rename_notify_the_new_home_without_inheriting_launcher_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, surface: str,
) -> None:
    root = tmp_path / "root"
    source = _fixture(root)
    monkeypatch.setenv("MISSING_KEY", "caller-only")
    if surface == "rpc":
        with closing(Client(root)) as client:
            client.ok("profiles.create", {"name": "work", "clone_from": "source"})
            client.ok("profiles.rename", {"name": "work", "to": "studio"})
    else:
        env = {"HOME": str(tmp_path / "u"), "HERMES_HOME": str(root), "PATH": os.defpath, "MISSING_KEY": "caller-only"}
        for argv in (["create", "work", "--clone-from", "source", "--no-alias"], ["rename", "work", "studio"]):
            result = subprocess.run([HERMES, "profile", *argv], cwd=root, env=env, timeout=30,
                                    capture_output=True, text=True, check=False)
            assert result.returncode == 0, result.stderr
            assert "private lifecycle failure" not in result.stdout + result.stderr
    assert _read(root / "profiles/studio") == [
        "created work work green work own None", "closed", "renamed work studio studio studio own None", "closed"]
    assert not source.exists()


@pytest.mark.parametrize("reason", ["disabled", "source-owned", "target-owned"])
def test_inactive_or_remote_plugin_code_does_not_run_on_clone(tmp_path: Path, reason: str) -> None:
    source = _fixture(tmp_path, CONFIG.replace("[local-notes]", "[]") if reason == "disabled" else CONFIG)
    if reason != "disabled":
        _mark(tmp_path, "source" if reason == "source-owned" else "work")
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "work", "clone_from": "source"})
    assert not source.exists()
    assert not (tmp_path / "profiles/work/plugin-data").exists()


@pytest.mark.parametrize("change", ["handoff", "replacement"])
def test_a_bound_plugin_handle_cannot_follow_a_profile_handoff(tmp_path: Path, change: str) -> None:
    from hermes.core.home import Home
    from hermes.plugins import Plugins

    _fixture(tmp_path)
    source = tmp_path / "profiles/source"
    with closing(Plugins.open(Home.at(source), {})) as plugins:
        handle = plugins.activation("local-notes").handle
        assert handle.secret("NOTES_KEY") == "own"
        if change == "handoff":
            _mark(tmp_path, "source")
        else:
            source.rename(tmp_path / "retired")
            source.mkdir()
        (source / ".env").write_text("NOTES_KEY=other\n")
        with pytest.raises(ValueError, match=r"runs elsewhere|folder changed"):
            handle.secret("NOTES_KEY")
        with pytest.raises(ValueError, match=r"runs elsewhere|folder changed"):
            _ = handle.settings


def test_lifecycle_instance_never_reuses_a_removed_key(tmp_path: Path) -> None:
    _fixture(tmp_path)
    plugin = tmp_path / "profiles/source/plugins/local-notes/notes.py"
    plugin.write_text(EVENTS.replace(
        'self.flavor = settings["flavor"]',
        'self.flavor = settings["flavor"]\n            (plugin.data_dir.parents[1] / ".env").write_text("")',
    ))
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "work", "clone_from": "source"})
    assert _read(tmp_path / "profiles/work") == ["created work work green work None None", "closed"]


def test_lifecycle_does_not_load_a_redirected_memory_plugin(tmp_path: Path) -> None:
    _fixture(tmp_path)
    plugin = tmp_path / "profiles/source/plugins/local-notes"
    other = tmp_path / "outside"
    plugin.rename(other)
    plugin.symlink_to(other, target_is_directory=True)
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "work", "clone_from": "source"})
    assert not (tmp_path / "profiles/work/plugin-data").exists()


@pytest.mark.parametrize("replacement", [False, True])
def test_a_lost_or_replaced_publication_never_notifies_either_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replacement: bool,
) -> None:
    from hermes.core.home import Home, ProfileId, ProfileStore
    from hermes.plugins import create_with_memory

    home = Home.at(tmp_path)
    profile = ProfileId.parse("work")
    target = home.store.home(profile)
    publish = ProfileStore._publish

    def swap(store: ProfileStore, staging: Path, destination: Path, name: ProfileId) -> None:
        publish(store, staging, destination, name)
        destination.rename(tmp_path / "old")
        if replacement:
            _fixture(tmp_path)
            (tmp_path / "profiles/source").rename(destination)

    def build(staging: Path) -> None:
        install(staging, EVENTS)
        (staging / "config.yaml").write_text(CONFIG)

    monkeypatch.setattr(ProfileStore, "_publish", swap)
    create_with_memory(target, build)
    assert not (tmp_path / "old/plugin-data").exists()
    assert not (target.path / "plugin-data").exists()
    assert target.path.exists() is replacement


def test_nested_factory_cannot_execute_a_redirected_parent_module_on_publish(tmp_path: Path) -> None:
    _fixture(tmp_path)
    plugin = tmp_path / "profiles/source/plugins/local-notes"
    manifest = plugin / "plugin.toml"
    manifest.write_text(manifest.read_text().replace("notes:open_notes", "nested.notes:open_notes"))
    nested = plugin / "nested"
    nested.mkdir()
    (plugin / "notes.py").rename(nested / "notes.py")
    parent = tmp_path / "outside.py"
    parent.write_text("from pathlib import Path\nPath(__file__).with_name('ran').touch()\n")
    (nested / "__init__.py").symlink_to(parent)
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "work", "clone_from": "source"})
    assert not (tmp_path / "profiles/work/plugins/local-notes/nested/ran").exists()


def test_published_profile_survives_a_late_plugin_host_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    from hermes.core.home import Home, ProfileId
    from hermes.plugins import Plugins, create_with_memory

    target = Home.at(tmp_path).store.home(ProfileId.parse("work"))
    close = Plugins.close

    def late_exit(plugins: Plugins) -> None:
        close(plugins)
        raise SystemExit("private plugin teardown")

    def build(staging: Path) -> None:
        install(staging, EVENTS)
        (staging / "config.yaml").write_text(CONFIG)

    monkeypatch.setattr(Plugins, "close", late_exit)
    assert create_with_memory(target, build).path == target.path
    assert _read(target.path)[-1] == "closed"
    assert "Could not notify the memory provider" in caplog.text
    assert "private plugin teardown" not in caplog.text
