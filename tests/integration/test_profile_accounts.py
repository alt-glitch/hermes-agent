"""Only copyable accounts move into a new agent. Source stores remain byte-for-byte intact."""

import json
import os
from contextlib import closing
from pathlib import Path

import pytest
from tests.integration.test_rpc_settings import Client

from hermes.model.credentials import AuthStore


def _grant_store(home: Path, key: str) -> Path:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yaml").write_text("model: local\n")
    (home / ".env").write_text(f"OPENAI_API_KEY={key}\nTELEGRAM_BOT_TOKEN=conflict\n")
    (home / ".anthropic_oauth.json").write_text("never-cloned")
    path = home / "auth.json"
    path.write_text(json.dumps({
        "version": 1,
        "providers": {
            "openai-codex": {"tokens": {"refresh_token": "single-codex", "access_token": "cached-codex"}},
            "xai-oauth": {"tokens": {"refresh_token": "single-xai"}},
            "nous": {"refresh_token": "single-nous"},
            "openrouter": {"api_key": key},
        },
        "credential_pool": {
            "anthropic": [{"id": "legacy", "access_token": "sk-ant-oat-legacy"},
                          {"id": "oauth", "auth_type": "oauth", "access_token": "cached-anthropic"},
                          {"id": "key", "auth_type": "api_key", "access_token": key, "request_count": 7}],
            "openai-codex": [{"id": "missing-type", "refresh_token": "single-untyped"}],
            "nous": [{"id": "agent", "auth_type": "oauth", "agent_key": key}],
            "plugin-provider": [{"id": "custom", "refresh_token": "single-plugin"}],
        },
    }))
    return path


@pytest.mark.parametrize("clone", [True, False])
def test_shared_login_follows_root_and_an_explicit_copy_preserves_usage_not_rotating_grants(
        tmp_path: Path, clone: bool) -> None:
    root = tmp_path / "home"
    auth = _grant_store(root, "provider-secret")
    before = auth.read_bytes()
    source = {"clone_from": "default"} if clone else {}
    with closing(Client(root)) as client:
        shared = client.ok("profiles.create", {"name": "shared", "share_auth": True, **source})
        copied = client.ok("profiles.create", {"name": "copy", "share_auth": False, **source})
    assert "provider-secret" not in json.dumps([shared, copied])
    assert auth.read_bytes() == before
    assert not (root / "profiles" / "shared" / "auth.json").exists()
    for name in ("shared", "copy"):
        folder = root / "profiles" / name
        assert "provider-secret" in (folder / ".env").read_text()
        assert "conflict" not in (folder / ".env").read_text()
        assert not (folder / ".anthropic_oauth.json").exists()
    destination = root / "profiles" / "copy" / "auth.json"
    assert os.name == "nt" or destination.stat().st_mode & 0o077 == 0
    raw = destination.read_text()
    assert all(text not in raw for text in ("single-", "cached-", "sk-ant-oat-"))
    doc = json.loads(raw)
    assert doc["providers"] == {"openrouter": {"api_key": "provider-secret"}}
    assert doc["credential_pool"]["anthropic"] == [
        {"id": "key", "auth_type": "api_key", "access_token": "provider-secret", "request_count": 7}]
    assert doc["credential_pool"]["nous"][0]["agent_key"] == "provider-secret"
    assert AuthStore.at(destination.parent).holder("openai-codex").path == auth


@pytest.mark.parametrize("share", [True, False])
def test_named_source_copies_only_its_own_accounts_and_refuses_a_corrupt_store(tmp_path: Path, share: bool) -> None:
    root = tmp_path / "home"
    primary = _grant_store(root, "default-secret")
    local = _grant_store(root / "profiles" / "local", "other-secret")
    original = primary.read_bytes(), local.read_bytes()
    with closing(Client(root)) as client:
        params = {"share_auth": share, "clone_from": "local"}
        client.ok("profiles.create", {"name": "child", **params})
        assert (primary.read_bytes(), local.read_bytes()) == original
        copied = (root / "profiles" / "child" / "auth.json").read_text()
        assert "other-secret" in copied and "default-secret" not in copied and "single-" not in copied
        local.write_bytes(b"{broken")
        assert client.fails("profiles.create", {"name": "blocked", **params}) == "conflict"
        assert not (root / "profiles" / "blocked").exists()
        assert local.read_bytes() == b"{broken" and primary.read_bytes() == original[0]


@pytest.mark.platforms("posix")
@pytest.mark.parametrize("kind", ["symlink", "hardlink", "fifo", "directory"])
def test_account_copy_requires_a_private_regular_file(
        tmp_path: Path, kind: str, monkeypatch: pytest.MonkeyPatch) -> None:
    original = tmp_path / "other"
    original.write_bytes(b'{"providers":{}}')
    source = tmp_path / "auth.json"
    if kind == "fifo":
        os.mkfifo(source)
    elif kind == "directory":
        source.mkdir()
    elif kind == "hardlink":
        os.link(original, source)
    else:
        source.symlink_to(original)
    destination = tmp_path / "new"
    destination.mkdir()
    store = AuthStore(source)
    if kind == "fifo":
        monkeypatch.setattr(store, "_document", lambda: pytest.fail("attempted to read a FIFO"))
    with pytest.raises(ValueError, match="regular login file"):
        store.copy_logins(destination)
    assert not (destination / "auth.json").exists()
    assert original.read_bytes() == b'{"providers":{}}'


@pytest.mark.platforms("posix")
def test_a_new_agent_never_mixes_keys_with_a_replacement_source(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from hermes.core.home import Home
    from hermes.core.profiles import clone
    from hermes.rpc import assembly, methods
    from hermes.rpc.handlers.profiles import profiles_create
    from hermes.rpc.server import Call, Connection, Fail

    directory = tmp_path / "profiles" / "launcher"
    _grant_store(directory, "original-key")
    mirror = clone.mirror_launch_env

    def replace(staging: Path, home: Home, *, keep_channels: bool = False) -> bool:
        copied = mirror(staging, home, keep_channels=keep_channels)
        directory.rename(tmp_path / "previous")
        _grant_store(directory, "replacement-key")
        return copied

    with closing(assembly.start(Home.at(directory))) as app:
        call = Call(Connection(send=lambda _: None), app.services)
        monkeypatch.setattr(clone, "mirror_launch_env", replace)
        with pytest.raises(Fail, match="changed"):
            profiles_create(call, methods.CreateProfile(name="child", share_auth=False))
        assert not (directory.parent / "child").exists()
        assert not list(directory.parent.glob(".child.staging-*"))
        assert "original-key" in (tmp_path / "previous" / "auth.json").read_text()
        assert "replacement-key" in (directory / "auth.json").read_text()


@pytest.mark.parametrize("guest", [
    {"auth_method": "anonymous", "anon_token": "anon_synthetic"},
    {"tokens": {"anon_token": "anon_synthetic"}},
    {"auth_method": "anonymous", "access_token": "guest_session"},
])
def test_copying_a_guest_login_keeps_the_original_owner_and_static_agent_key(
    tmp_path: Path, guest: dict[str, object],
) -> None:
    store = AuthStore.at(tmp_path)
    static = {"id": "private-key", "auth_type": "oauth", "agent_key": "static-local", "request_count": 6}
    store.path.write_text(json.dumps({"providers": {"nous": guest}, "credential_pool": {"nous": [
        static, {"id": "guest", **guest}, {"id": "mirror", "source": "device_code", "access_token": "guest_session"},
    ]}}))
    before = store.path.read_bytes()
    target = tmp_path / "profiles" / "copy"
    target.mkdir(parents=True)
    assert store.copy_logins(target) == {"nous": True}
    assert store.path.read_bytes() == before
    document = json.loads((target / "auth.json").read_text())
    assert document["credential_pool"]["nous"] == [static]
    assert "nous" not in document["providers"]
    assert AuthStore.at(target).read().borrows("nous")
