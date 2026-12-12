"""Only an active memory provider's own config travels into a profile clone."""

import os
import stat
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.core.config import yaml


@pytest.mark.parametrize("provider", ["hindsight", "honcho", "mem0", "my-provider.v2"])
def test_clone_keeps_selected_memory_settings_private(tmp_path: Path, provider: str) -> None:
    source = tmp_path / "profiles/source"
    nested = source / provider / "nested"
    nested.mkdir(parents=True)
    (source / "config.yaml").write_text(yaml.render({"memory": {"provider": provider}}))
    own = {"config.json": b'{"apiKey":"synthetic"}', "nested/data": b'\x00\xff'}
    for name, raw in own.items():
        file = source / provider / name
        file.write_bytes(raw)
        file.chmod(0o644)
    (source / f"{provider}.json").write_bytes(b'{"scope":"own"}')
    (source / "inactive.json").write_bytes(b'{"scope":"other"}')
    (source / "inactive").mkdir()
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "copied", "clone_from": "source", "share_auth": True})
    copied = source.parent / "copied"
    assert not (copied / "inactive").exists() and not (copied / "inactive.json").exists()
    assert (copied / f"{provider}.json").read_bytes() == b'{"scope":"own"}'
    for name, raw in own.items():
        assert (copied / provider / name).read_bytes() == raw
    if os.name == "posix":
        assert stat.S_IMODE((source / provider / "config.json").stat().st_mode) == 0o644
        for file in [copied / f"{provider}.json", *(copied / provider / name for name in own)]:
            assert stat.S_IMODE(file.stat().st_mode) == 0o600


@pytest.mark.parametrize("provider", [
    "../outside", "x/y", "hidden name", ".ssh", "profiles", "auth", "Auth", "slack_tokens", "gateway",
    "ui-preferences", "shell-hooks-allowlist", "guest_handoff", "rpc", "sessions", "vault", "cache",
    "platforms", "shared", "gateway-connection-tokens",
])
def test_memory_provider_cannot_select_another_profiles_keys_or_history(tmp_path: Path, provider: str) -> None:
    source = tmp_path / "profiles/source"
    (source / provider).mkdir(parents=True)
    (source / "config.yaml").write_text(yaml.render({"memory": {"provider": provider}}))
    (source / provider / "other").write_bytes(b"private")
    flat = source / f"{provider}.json"
    if provider.lower() != "auth":
        flat.write_bytes(b"private")
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "copied", "clone_from": "source", "share_auth": True})
    copied = source.parent / "copied"
    assert all(file.read_bytes() != b"private" for file in copied.rglob("*") if file.is_file())


def test_memory_settings_never_follow_links_or_read_special_files(tmp_path: Path) -> None:
    source = tmp_path / "profiles/source"
    directory = source / "provider"
    directory.mkdir(parents=True)
    (source / "config.yaml").write_text("memory:\n  provider: provider\n")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    private = outside / "private"
    private.write_text("another account")
    (source / "provider.json").symlink_to(private)
    (directory / "file").symlink_to(private)
    (directory / "folder").symlink_to(outside, target_is_directory=True)
    (directory / "config.json").write_text("{}")
    os.link(private, directory / "alias")
    if hasattr(os, "mkfifo"):
        os.mkfifo(directory / "pipe")
    with closing(Client(tmp_path)) as client:
        client.ok("profiles.create", {"name": "copied", "clone_from": "source", "share_auth": True})
    copied = source.parent / "copied"
    assert not os.path.lexists(copied / "provider.json")
    assert list((copied / "provider").iterdir()) == [copied / "provider/config.json"]
    assert private.read_text() == "another account"


def test_a_memory_provider_change_before_copying_cannot_pair_new_config_with_old_keys(tmp_path: Path) -> None:
    from hermes.core.home import Home, ProfileId
    from hermes.core.profiles import clone

    home = Home.at(tmp_path)
    config = tmp_path / "config.yaml"
    config.write_text("memory:\n  provider: honcho\n")
    (tmp_path / "honcho.json").write_text('{"account":"private"}')
    prepared = clone.prepare(clone.CloneRequest(source=home, launch=home, soul="new"))
    config.write_text("memory:\n  provider: mem0\n")

    def build(path: Path) -> None:
        clone.build(path, prepared)

    with pytest.raises(clone.CloneRefused) as exc:
        home.store.create(ProfileId.parse("copied"), build)
    assert exc.value.reason is clone.Refusal.SOURCE_CHANGED
    assert not (tmp_path / "profiles/copied").exists()
