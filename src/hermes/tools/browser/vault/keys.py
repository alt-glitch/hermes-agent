"""The local vault's key. All transitions run under VaultStore's cross-process lock.

An existing file wins, even with a keyring pointer present. That makes a partial move readable
and retryable. A pointer belongs to one directory. A profile copied to another directory may
read that entry and make its own, but may never overwrite or delete the original.
"""

import importlib
import json
import logging
import re
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken

from hermes.core import fs

SERVICE = "Hermes Agent vault key"
logger = logging.getLogger(__name__)


class VaultError(Exception):
    """Safe to show. Never include backend messages, key material or item values."""


class Unavailable(VaultError):
    """An optional keyring or its OS credential store could not be used."""


class Backend(Protocol):
    def get_password(self, service: str, account: str, /) -> str | None: ...
    def set_password(self, service: str, account: str, password: str, /) -> None: ...
    def delete_password(self, service: str, account: str, /) -> None: ...


def _request[T](operation: Callable[[], T]) -> T:
    try:
        return operation()
    except Exception as exc:  # Third-party credential stores choose their own errors, sometimes with the value.
        raise Unavailable(f"the OS keychain did not answer ({type(exc).__name__})") from None


def _system_backend() -> Backend:
    try:
        keyring = importlib.import_module("keyring")
    except ImportError:
        raise Unavailable("the keychain feature is not installed (`hermes pm install --extra keychain`)") from None
    backend = _request(keyring.get_keyring)
    # Use only the preferred child. ChainerBackend may otherwise fall through to a plaintext file.
    while (children := getattr(backend, "backends", None)):
        backend = children[0]
    module = type(backend).__module__
    refused = ("keyring.backends.fail", "keyring.backends.null", "keyring.backends.chainer", "keyrings.alt")
    if module.startswith(refused):
        raise Unavailable(f"no OS keychain is reachable from this session (keyring backend: "
                          f"{module}.{type(backend).__name__})")
    return backend


@dataclass(frozen=True, slots=True)
class Reference:
    account: str
    vault_dir: str

    def encode(self) -> str:
        return json.dumps({"storage": "keychain", "service": SERVICE, "account": self.account,
                           "vault_dir": self.vault_dir}, indent=2)


@dataclass(frozen=True, slots=True)
class Location:
    file: Path | None
    entry: Reference | None


class Keys:
    def __init__(self, base: Path, *, storage: str, backend: Backend | None) -> None:
        self.file = base / "vault.key"
        self.pointer = base / "vault.keyref"
        self.ciphertext = base / "vault.json.enc"
        self.storage = storage
        self._backend = backend

    @property
    def backend(self) -> Backend:
        if self._backend is None:
            self._backend = _system_backend()
        return self._backend

    def label(self) -> str:
        try:
            return str(getattr(self.backend, "name", "") or type(self.backend).__name__)
        except Unavailable as exc:
            return f"unavailable: {exc}"

    def reference(self) -> Reference | None:
        try:
            record = json.loads(self.pointer.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        except (ValueError, OSError) as exc:
            raise VaultError(f"vault.keyref is unreadable ({type(exc).__name__}); see `hermes vault key`") from None
        if (not isinstance(record, dict) or record.get("storage") != "keychain" or
                record.get("service", SERVICE) != SERVICE or not isinstance(account := record.get("account"), str) or
                not re.fullmatch(r"vault-[0-9a-f]{32}", account)):
            raise VaultError("vault.keyref does not describe a keychain entry; see `hermes vault key`")
        return Reference(account, str(record.get("vault_dir") or ""))

    def location(self) -> Location:
        return Location(self.file if self.file.exists() else None, self.reference())

    def _owns(self, ref: Reference) -> bool:
        return ref.vault_dir == str(self.pointer.parent.resolve())

    def _load(self, ref: Reference) -> bytes | None:
        backend = self.backend
        value = _request(lambda: backend.get_password(SERVICE, ref.account))
        return value.encode("ascii") if value and value.isascii() else None

    def _forget(self, ref: Reference) -> bool:
        if not self._owns(ref):
            return True
        try:
            backend = self.backend
            # Some keyrings raise when a previous attempt already removed the entry.
            with suppress(Unavailable):
                _request(lambda: backend.delete_password(SERVICE, ref.account))
            return _request(lambda: backend.get_password(SERVICE, ref.account)) is None
        except Unavailable:
            return False

    def _opens(self, key: bytes | None) -> bool:
        if not key:
            return False
        try:
            cipher = Fernet(key)
            if self._has_items():
                cipher.decrypt(self.ciphertext.read_bytes())
        except (ValueError, InvalidToken):
            return False
        return True

    def _has_items(self) -> bool:
        return self.ciphertext.exists() and self.ciphertext.stat().st_size > 0

    def _publish(self, key: bytes, existing: Reference | None = None) -> None:
        """Keep the old source until both readback and publication have succeeded."""
        backend = self.backend
        reuse = existing is not None and self._owns(existing)
        ref = (existing if existing and reuse else
               Reference(f"vault-{uuid.uuid4().hex}", str(self.file.parent.resolve())))
        try:
            _request(lambda: backend.set_password(SERVICE, ref.account, key.decode("ascii")))
            check = self._load(ref)
            if check != key or not self._opens(check):
                raise Unavailable("the OS keychain did not return the key it was given")
            if not reuse:
                fs.write_secret(self.pointer, ref.encode())
        except (Unavailable, OSError):
            # A write may have landed before a later fsync failed. Preserve any published entry.
            if not reuse and self.reference() != ref:
                self._forget(ref)
            raise

    def _read(self) -> bytes | None:
        if self.file.exists():
            return self.file.read_bytes().strip()
        if (ref := self.reference()) is None:
            return None
        try:
            key = self._load(ref)
        except Unavailable as exc:
            raise VaultError(f"cannot read the vault key from the OS keychain: {exc}") from None
        if key and not self._owns(ref) and self._opens(key):
            try:
                self._publish(key)
            except (Unavailable, OSError):
                logger.warning("Could not give the copied vault its own keychain entry")
        return key

    def _missing(self) -> VaultError:
        return VaultError(f"The vault key could not be found. vault.json.enc in {self.file.parent} was left "
                          "untouched. If this profile came from another machine, run `hermes vault key migrate "
                          "--to file` there and copy its vault.key next to vault.json.enc. "
                          "`hermes vault key` shows where the key is expected.")

    def cipher(self) -> Fernet:
        key = self._read()
        if key is None:
            if self._has_items():
                raise self._missing()
            key = Fernet.generate_key()
            if self.storage == "keychain":
                try:
                    self._publish(key)
                except Unavailable as exc:
                    logger.warning("vault.key_storage is keychain, but %s; using %s instead", exc, self.file)
                else:
                    return Fernet(key)
            fs.write_secret(self.file, key)
        try:
            return Fernet(key)
        except ValueError:
            raise VaultError("vault file could not be decrypted (key mismatch or corruption)") from None

    def migrate(self, target: str) -> None:
        if target not in ("file", "keychain"):
            raise VaultError("key storage must be 'file' or 'keychain'")
        ref = self.reference()
        if self.file.exists():
            key = self.file.read_bytes().strip()
            if not self._opens(key):
                raise VaultError(f"{self.file} does not decrypt vault.json.enc, so the key was not moved and "
                                 "nothing was deleted. If the vault's key is in the OS keychain, move this "
                                 "vault.key aside and run `hermes vault key` again.")
            if target == "keychain":
                try:
                    self._publish(key, ref)
                except (OSError, Unavailable) as exc:
                    raise VaultError(f"could not move the vault key to the OS keychain ({exc}); "
                                     f"it stays in {self.file}") from None
                self.file.unlink()
                return
        elif ref is None:
            if self._has_items():
                raise self._missing()
            if target == "keychain":
                _ = self.backend  # Validate availability without creating an unused key.
            return
        elif target == "keychain":
            if not self._opens(self._read()):
                raise self._missing()
            return
        else:
            key = self._load(ref)
            if not key or not self._opens(key):
                raise self._missing()
            fs.write_secret(self.file, key)
            check = self.file.read_bytes().strip()
            if check != key or not self._opens(check):
                self.file.unlink()
                raise VaultError(f"could not write {self.file}; the key stays in the OS keychain")
        if ref and self._forget(ref):
            self.pointer.unlink(missing_ok=True)
