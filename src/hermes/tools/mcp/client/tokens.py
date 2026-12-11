"""The token files of `auth: oauth` servers (`hermes mcp login` writes them); no SDK here.

The files (unchanged, so existing sign-ins keep working): `HERMES_HOME/mcp-tokens/<name>.json` holds the
token (`access_token`, `token_type`, `refresh_token`, `expires_in`, `scope`, plus `expires_at`, an absolute
epoch, and `hermes_issuer`); `<name>.client.json` the registered client; `<name>.meta.json` the
authorization server's metadata. Files are 0600 in a 0700 directory.

"""

import contextlib
import json
import logging
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, write_secret

logger = logging.getLogger(__name__)

SKEW = 60.0
_SAFE = re.compile(r"[^\w\-]")


class SignInNeeded(Exception):
    """The server wants a sign-in only the user can give (`hermes mcp login <name>`)."""


def safe_name(server: str) -> str:
    return _SAFE.sub("_", server)[:128]


def token_dir(home: Path) -> Path:
    return home / "mcp-tokens"


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with contextlib.suppress(OSError):
        path.parent.chmod(0o700)
    write_secret(path, json.dumps(dict(data), indent=2).encode())


@dataclass(frozen=True, slots=True)
class Tokens:
    """One server's token files."""

    home: Path
    server: str
    url: str = ""

    def path(self, suffix: str = ".json") -> Path:
        return token_dir(self.home) / f"{safe_name(self.server)}{suffix}"

    def stored(self) -> dict[str, Any] | None:
        return _read(self.path())

    def present(self) -> bool:
        token = self.stored()
        return bool(token and token.get("access_token"))

    def due(self) -> bool:
        """The stored token expires within a minute and can be refreshed."""
        token = self.stored() or {}
        expires = token.get("expires_at")
        return bool(token.get("refresh_token")) and isinstance(expires, (int, float)) and expires - SKEW < time.time()

    def save(self, token: Mapping[str, Any], *, issuer: Any = None) -> None:
        data = {k: v for k, v in token.items() if v is not None}
        if isinstance(data.get("expires_in"), (int, float)):
            data["expires_at"] = time.time() + float(data["expires_in"])
        if issuer:
            data["hermes_issuer"] = str(issuer)
        _write(self.path(), data)

    def client(self) -> dict[str, Any] | None:
        return _read(self.path(".client.json"))

    def save_client(self, client: Mapping[str, Any]) -> None:
        _write(self.path(".client.json"), client)

    def meta(self) -> dict[str, Any] | None:
        return _read(self.path(".meta.json"))

    def save_meta(self, meta: Mapping[str, Any]) -> None:
        _write(self.path(".meta.json"), meta)

    def clear(self) -> None:
        for suffix in (".json", ".client.json", ".meta.json"):
            self.path(suffix).unlink(missing_ok=True)

    def stamp(self) -> tuple[int, int]:
        """Changes whenever another process writes the token file."""
        try:
            st = self.path().stat()
        except OSError:
            return (0, 0)
        return (st.st_mtime_ns, st.st_ino)

    def hold_refresh_lock(self) -> threading.Event:
        """Take `<name>.json.refresh.lock` on a thread of its own (the lock belongs to the thread that took
        it, and the event loop's work moves between threads); setting the returned event lets it go."""
        lock = FileLock(self.path(".json.refresh.lock"), timeout=30)
        taken, release, failed = threading.Event(), threading.Event(), []

        def hold() -> None:
            try:
                lock.acquire()
            except Exception as exc:
                failed.append(exc)
                taken.set()
                return
            taken.set()
            release.wait(120)
            lock.release()

        threading.Thread(target=hold, daemon=True, name=f"mcp-refresh-{self.server}").start()
        taken.wait()
        if failed:
            raise failed[0]
        return release


