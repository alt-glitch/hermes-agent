"""An OS keychain for tests: a `keyring` backend keeping its secrets in the JSON file `KEYRING_STANDIN_FILE` names.
Selected with `PYTHON_KEYRING_BACKEND=tests.integration.keyring_standin.Keychain` (the repository on PYTHONPATH),
so the code under test uses `keyring` exactly as with a real keychain. Its module is not one of keyring's own
fail/null/alt backends, which the google port (like main's plugin) refuses as "not a keychain"."""

import json
import os
from pathlib import Path

from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class Keychain(KeyringBackend):
    priority = 1.0

    def _path(self) -> Path:
        return Path(os.environ["KEYRING_STANDIN_FILE"])

    def _read(self) -> dict[str, str]:
        path = self._path()
        return json.loads(path.read_text()) if path.exists() else {}

    def get_password(self, service: str, username: str) -> str | None:
        return self._read().get(f"{service}\n{username}")

    def set_password(self, service: str, username: str, password: str) -> None:
        data = self._read()
        data[f"{service}\n{username}"] = password
        self._path().write_text(json.dumps(data))

    def delete_password(self, service: str, username: str) -> None:
        data = self._read()
        if data.pop(f"{service}\n{username}", None) is None:
            raise PasswordDeleteError(username)
        self._path().write_text(json.dumps(data))
