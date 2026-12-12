"""One profile's outbound file rule on resolved host files. No network or provider needed."""

import os
from pathlib import Path

import pytest

from hermes.core.home import Home, push
from hermes.core.media_delivery import Policy
from hermes.core.scope import Principal, Scope
from hermes.gateway.config import GatewaySettings
from hermes.gateway.inbound.media import directives
from hermes.gateway.types import MediaKind


def _file(path: Path, *, fresh: bool = True) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("synthetic file")
    if not fresh:
        os.utime(path, (100, 100))
    return path


@pytest.mark.parametrize("relative", [
    ".env", ".op.env", "config.yaml", "auth.json", "state.db", "state.db-wal", "state.db-shm", "sessions/chat",
    "kanban.db-journal", "kanban/boards/shared/kanban.db", "browser-profile/Cookies", "webapp/token",
    "platforms/pairing/key", "platforms/whatsapp/session/id", "vault/session", "cache/bws_cache.json", "mcp-tokens/key",
    "profiles/beta/google_token.json", "profiles/beta/home/.ssh/id", "profiles/beta/auth.json",
    "profiles/beta/kanban.db-shm", "cache/images/.ENVRC", "downloads/connectors/.env.production",
])
def test_recent_secrets_stay_private_across_profiles(tmp_path: Path, relative: str) -> None:
    home = Home.at(tmp_path / "home")
    policy = Policy.parse({"media_delivery_allow_dirs": [str(tmp_path)]}, {"HOME": str(tmp_path)})
    source = _file(home / relative)
    assert policy.resolve(str(source), home) is None


@pytest.mark.parametrize("key", ["HOME", "HERMES_REAL_HOME"])
def test_no_lookup_through_aliased_credential_directory(tmp_path: Path, key: str) -> None:
    home = Home.at(tmp_path / "home")
    users = tmp_path / "users"
    users.mkdir()
    source = _file(tmp_path / "keys" / "id")
    (users / ".ssh").symlink_to(source.parent, target_is_directory=True)
    assert Policy.parse({}, {key: str(users)}).resolve(str(source), home) is None


def test_configured_roots_and_named_caches_with_recency_off(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "home")
    allowed = _file(tmp_path / "delivery" / "photo.png", fresh=False)
    external = _file(tmp_path / "delivery-other" / "old.txt", fresh=False)
    tree = {"gateway": {"strict": '"true"', "trust_recent_files": "false",
                        "media_delivery_allow_dirs": "~/other,~/delivery"}}
    policy = GatewaySettings.parse(tree, {"HOME": str(tmp_path)}).media
    assert policy.resolve("~/delivery/photo.png", home) == allowed
    assert policy.resolve(str(external), home) is None
    assert policy.resolve(str(_file(tmp_path / "fresh.txt")), home) is None
    for relative in ("cache/images/img.png", "cache/generated/song.wav", "profiles/beta/cache/documents/report.pdf",
                     "kanban/boards/shared/attachments/42/file", "downloads/connectors/returned.txt"):
        path = _file(home / relative, fresh=False)
        assert policy.resolve(str(path), home) == path
    link = home / "cache/images/linked.txt"
    link.symlink_to(external)
    assert policy.resolve(str(link), home) is None
    files, text = directives(f"Here\nMEDIA:{allowed}\nMEDIA:{link}", home=home, policy=policy)
    assert len(files) == 1 and files[0].path == allowed and files[0].kind == MediaKind.IMAGE
    assert "Here" in text and str(link) not in text


def test_env_and_time_window_and_explicit_kanban_paths(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "home")
    recent = _file(tmp_path / "fresh.txt")
    old = _file(tmp_path / "old.txt", fresh=False)
    pinned = _file(tmp_path / "private.sqlite-wal")
    shared = _file(tmp_path / "shared" / "old.txt", fresh=False)
    allowed = _file(tmp_path / "approved" / "old.txt", fresh=False)
    env = {"HERMES_MEDIA_DELIVERY_STRICT": "yes", "HERMES_MEDIA_TRUST_RECENT_SECONDS": "120",
           "HERMES_MEDIA_ALLOW_DIRS": os.pathsep.join([str(allowed.parent), str(tmp_path / "other")]),
           "HERMES_KANBAN_DB": str(tmp_path / "private.sqlite"),
           "HERMES_KANBAN_ATTACHMENTS_ROOT": str(shared.parent)}
    policy = Policy.parse({"strict": False, "media_delivery_allow_dirs": str(tmp_path)}, env)
    assert policy.resolve(str(old), home) is None
    assert policy.resolve(str(recent), home) == recent
    assert policy.resolve(str(pinned), home) is None
    assert policy.resolve(str(shared), home) == shared
    assert policy.resolve(str(allowed), home) == allowed
    assert Policy.parse({}, {**env, "HERMES_MEDIA_TRUST_RECENT_SECONDS": "0"}).resolve(str(recent), home) is None
    assert Policy.parse({}, {}).resolve(str(old), home) == old


def test_ineligible_paths_are_dropped_before_a_send(tmp_path: Path) -> None:
    home = Home.at(tmp_path / "home")
    policy = Policy.parse({}, {"HOME": str(tmp_path)})
    valid = _file(tmp_path / "photo.png")
    private = _file(home / "config.yaml")
    alias = valid.parent / "misleading.jpg"
    alias.symlink_to(private)
    files, text = directives(f"MEDIA:{alias}", home=home, policy=policy)
    assert not files and str(alias) not in text and "could not be shared" in text
    for invalid in (".", "photo.png", str(valid.parent), "/dev/null", str(valid) + "\x00", "//host/file"):
        assert policy.resolve(invalid, home) is None
    actor = Principal("person")
    with push(scope=Scope("hosted", "worker", actor, owner=actor, can_administer=True)):
        assert policy.resolve(str(valid), home) is None
