"""Exercise real encrypted files, with the operating system replaced by an in-memory credential store."""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from hermes.tools.browser.vault.keys import SERVICE, VaultError
from hermes.tools.browser.vault.store import VaultStore


class Ring:
    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self.wrong = self.locked = self.keep = False

    def get_password(self, service: str, account: str) -> str | None:
        assert service == SERVICE
        if self.locked:
            raise OSError("locked; private backend detail")
        if self.wrong and account in self.entries:
            return "not the key"
        return self.entries.get(account)

    def set_password(self, service: str, account: str, password: str) -> None:
        assert service == SERVICE
        if self.locked:
            raise OSError(password)
        self.entries[account] = password

    def delete_password(self, service: str, account: str) -> None:
        assert service == SERVICE
        if self.keep:
            raise OSError("still here")
        del self.entries[account]


def _add(store: VaultStore) -> str:
    values = {"identifier": "person", "identifier_type": "username", "password": "test-secret"}
    return store.add("login", "Example", values, "https://example.test").id


def test_verified_round_trip_and_retry_partial_cleanup(tmp_path: Path) -> None:
    ring = Ring()
    store = VaultStore(tmp_path, backend=ring)
    handle = _add(store)
    before = store.path.read_bytes()
    key = store.key_path.read_bytes()
    where = store.migrate_key("keychain")
    assert where.entry and where.file is None
    assert not store.key_path.exists() and key not in store.keys.pointer.read_bytes()
    assert ring.entries == {where.entry.account: key.decode()}
    assert store.migrate_key("keychain") == where
    assert store.snapshot()[handle][1] == {"password": "test-secret"}
    ring.keep = True
    partial = store.migrate_key("file")
    assert partial.file == store.key_path and partial.entry == where.entry
    assert store.key_path.read_bytes() == key and stat.S_IMODE(store.key_path.stat().st_mode) == 0o600
    ring.keep = False
    assert store.migrate_key("file").entry is None
    assert not store.keys.pointer.exists() and not ring.entries
    assert store.path.read_bytes() == before and store.items()[0].id == handle


def test_wrong_or_locked_backend_never_removes_source_or_exposes_key(tmp_path: Path) -> None:
    ring = Ring()
    store = VaultStore(tmp_path, backend=ring)
    handle = _add(store)
    key = store.key_path.read_bytes()
    for ring.wrong, ring.locked in ((True, False), (False, True)):
        with pytest.raises(VaultError) as error:
            store.migrate_key("keychain")
        assert key.decode() not in str(error.value)
        assert store.key_path.read_bytes() == key and store.items()[0].id == handle
        assert not ring.entries and not store.keys.pointer.exists()


def test_an_unreachable_or_conflicting_key_preserves_both_copies(tmp_path: Path) -> None:
    ring = Ring()
    store = VaultStore(tmp_path, storage="keychain", backend=ring)
    handle = _add(store)
    ciphertext = store.path.read_bytes()
    original = ring.entries.copy()
    assert not store.key_path.exists()
    ring.locked = True
    with pytest.raises(VaultError) as error:
        _add(store)
    assert "private backend detail" not in str(error.value)
    ring.locked = False
    store.key_path.write_bytes(Fernet.generate_key())
    for target in ("file", "keychain"):
        with pytest.raises(VaultError, match="does not decrypt"):
            store.migrate_key(target)
    assert store.key_path.exists() and ring.entries == original and store.path.read_bytes() == ciphertext
    store.key_path.unlink()
    assert store.items()[0].id == handle


@pytest.mark.parametrize("read", [True, False])
def test_moving_a_copied_key_does_not_remove_the_original(tmp_path: Path, read: bool) -> None:
    ring = Ring()
    original = VaultStore(tmp_path / "original", storage="keychain", backend=ring)
    handle = _add(original)
    shared = ring.entries.copy()
    copy = VaultStore(tmp_path / "copy", backend=ring)
    shutil.copytree(original.base, copy.base)
    if read:
        assert copy.items()[0].id == handle
        assert len(ring.entries) == 2
    assert copy.migrate_key("file").entry is None
    assert ring.entries == shared and original.items() == copy.items()
    original.migrate_key("file")
    assert not ring.entries and copy.items()[0].id == handle


def test_untrusted_pointer_cannot_target_another_service(tmp_path: Path) -> None:
    ring = Ring()
    store = VaultStore(tmp_path, backend=ring)
    _add(store)
    store.keys.pointer.write_text(json.dumps({"storage": "keychain", "service": "unrelated",
                                               "account": "vault-" + "a" * 32, "vault_dir": str(store.base)}))
    with pytest.raises(VaultError, match=r"vault\.keyref"):
        store.migrate_key("keychain")
    assert not ring.entries and store.key_path.exists()


def test_manager_opt_out_preserves_pinned_binary_and_sibling(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("vault:\n  bitwarden:\n    binary_path: /bin/true\n  onepassword:\n    account: test\n")
    env = {"HOME": str(tmp_path / "user"), "HERMES_HOME": str(tmp_path), "PATH": os.environ["PATH"]}

    def sources(*args: str) -> str:
        return subprocess.run([Path(sys.executable).with_name("hermes"), "vault", "sources", *args],
                              text=True, env=env, capture_output=True, timeout=45, check=True).stdout

    assert "detected" in sources()
    assert "off" in sources("--disable", "bitwarden")
    assert "turned off" in sources()
    assert "on" in sources("--enable", "bitwarden")
    assert "detected" in sources()
    assert "binary_path: /bin/true" in config.read_text() and "account: test" in config.read_text()
    assert "enabled:" not in config.read_text()
