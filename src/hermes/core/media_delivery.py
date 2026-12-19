"""The outbound attachment rule, shared by gateway replies and hosted app calls.

Keep the operator's policy on the profile, without retaining its environment. Resolve a file
at delivery, including any links and profiles created since the gateway started.
"""

import hashlib
import os
import stat
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core import layout
from hermes.core.home import Home, ProfileState, binding
from hermes.core.paths import expand_user, user_home
from hermes.core.scalars import parse_bool, parse_float

_SYSTEM = ("/etc", "/proc", "/sys", "/dev", "/root", "/boot", "/var/log", "/var/lib", "/var/run")
_PRIVATE = (".ssh", ".aws", ".gnupg", ".kube", ".docker", ".config", ".azure", ".gcloud", "Library/Keychains",
            *layout.HOME_CREDENTIAL_FILES)
_PROFILE = (*layout.CREDENTIAL_FILES, *layout.CREDENTIAL_DIRS, layout.CONFIG_YAML, "credentials", "webapp",
            "sessions", "browser-profile", "backups/config", "backups/state")
_CACHES = ("image_cache", "audio_cache", "video_cache", "document_cache", "browser_screenshots",
           "cache/images", "cache/audio", "cache/videos", "cache/documents", "cache/screenshots", "cache/generated",
           layout.CONNECTOR_DOWNLOADS, "kanban/attachments")
_SIDECARS = ("", "-wal", "-shm", "-journal")


def _flag(value: object, default: bool) -> bool:
    """A malformed config value must not make a private file eligible to send."""
    if value is None:
        return default
    if isinstance(value, str):
        value = value.strip().strip("\"'").strip()
        if not value:
            return False
    return parse_bool(value, default=not default)


def _roots(raw: object, env: Mapping[str, str]) -> tuple[Path, ...]:
    values = raw if isinstance(raw, (list, tuple)) else (raw,)
    return tuple(root for item in values if isinstance(item, str)
                 for group in item.split(os.pathsep) for entry in group.split(",")
                 if (root := Path(expand_user(entry.strip(), env))).is_absolute())


def _private(path: Path, base: Path, names: tuple[str, ...]) -> bool:
    # A credential directory may itself point outside the home.
    return any(path.is_relative_to(base / name) or path.is_relative_to((base / name).resolve()) for name in names)


def _database(path: Path, db: Path) -> bool:
    return any(path == db.with_name(db.name + suffix).resolve() for suffix in _SIDECARS)


def _board(path: Path, base: Path) -> Path | None:
    boards = base / "kanban" / "boards"
    if path.is_relative_to(boards) and len(tail := path.relative_to(boards).parts) >= 2:
        return boards / tail[0]
    return None


@dataclass(frozen=True, slots=True)
class Policy:
    strict: bool = False
    recent_seconds: float = 600
    roots: tuple[Path, ...] = ()
    accounts: tuple[Path, ...] = ()
    board_db: Path | None = None

    @classmethod
    def parse(cls, gateway: object, environ: Mapping[str, str]) -> Policy:
        config = gateway if isinstance(gateway, Mapping) else {}
        strict = _flag(environ.get("HERMES_MEDIA_DELIVERY_STRICT", config.get("strict")), False)
        recent = _flag(environ.get("HERMES_MEDIA_TRUST_RECENT_FILES", config.get("trust_recent_files")), True)
        seconds = environ.get("HERMES_MEDIA_TRUST_RECENT_SECONDS", config.get("trust_recent_files_seconds"))
        window = max(0.0, parse_float(seconds, 600)) if recent else 0.0
        allowed = environ.get("HERMES_MEDIA_ALLOW_DIRS", config.get("media_delivery_allow_dirs"))
        roots = _roots(allowed, environ) + _roots(environ.get("HERMES_KANBAN_ATTACHMENTS_ROOT"), environ)
        users = (user_home(environ), environ.get("HERMES_REAL_HOME"), user_home({}))
        accounts = tuple(dict.fromkeys(Path(name) for name in users if name and Path(name).is_absolute()))
        db = environ.get("HERMES_KANBAN_DB")
        return cls(strict, window, roots, accounts, Path(expand_user(db, environ)) if db else None)

    def resolve(self, raw: str, home: Home) -> Path | None:
        """Only an existing regular file, judged by its absolute target. Never use a process cwd."""
        scope = binding().scope
        if scope is not None and not scope.is_local:
            return None
        if not raw or "\x00" in raw or raw.startswith(("\\\\", "//", "\\??\\")) or "GLOBALROOT" in raw.upper():
            return None
        if self.accounts and raw.startswith(("~/", "~\\")):
            raw = str(self.accounts[0] / raw[2:])
        candidate = Path(raw)
        if not candidate.is_absolute() or candidate.name.casefold() in layout.PROJECT_ENV_NAMES:
            return None
        try:
            path = candidate.resolve(strict=True)
            if path.name.casefold() in layout.PROJECT_ENV_NAMES:
                return None
            info = path.stat()
            if not stat.S_ISREG(info.st_mode):
                return None
            return path if self._allowed(path, info.st_mtime, home) else None
        except (OSError, RuntimeError, ValueError):
            return None

    def _allowed(self, path: Path, modified: float, home: Home) -> bool:
        store = home.store
        profiles = (home.path, home.root, *(store.home(p).path for p in store.profiles(frozenset(ProfileState))))
        homes = tuple(dict.fromkeys(p.resolve() for p in profiles))
        users = (*self.accounts, *(p / "home" for p in homes))
        if any(_private(path, user.resolve(), _PRIVATE) for user in users):
            return False
        if self.board_db and _database(path, self.board_db):
            return False
        trusted = False
        for base in homes:
            if (_private(path, base, _PROFILE) or _database(path, base / layout.STATE_DB)
                    or _database(path, base / "kanban.db")):
                return False
            # Cache links must not extend trust to another folder.
            if any(path.is_relative_to(base / entry) for entry in _CACHES):
                trusted = True
            if board := _board(path, base):
                if _database(path, board / "kanban.db"):
                    return False
                if path.is_relative_to(board / "attachments"):
                    trusted = True
        if trusted or any(path.is_relative_to(root.resolve()) for root in self.roots):
            return True
        user = self.accounts[0].resolve() if self.accounts else None
        for entry in _SYSTEM:
            root = Path(entry).resolve()
            if root != user and path.is_relative_to(root):
                return False
        return not self.strict or (self.recent_seconds > 0 and time.time() - modified <= self.recent_seconds)



@dataclass(frozen=True, slots=True)
class Checked:
    """A file's size and sha256 when it was checked for sending (harness item 65). Adapters send by path and some
    read it after their send returns (LINE serves it by URL, SimpleX uploads it later), so the bytes are not copied:
    each attempt re-reads the file and goes ahead only while it is still what was checked."""

    path: Path
    size: int
    sha256: str

    @classmethod
    def of(cls, path: Path) -> Checked:
        """Raises OSError when it cannot be read."""
        return cls(path, *_digest(path))

    def unchanged(self) -> bool:
        try:
            return _digest(self.path) == (self.size, self.sha256)
        except OSError:
            return False


def _digest(path: Path) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as reader:
        while chunk := reader.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()
