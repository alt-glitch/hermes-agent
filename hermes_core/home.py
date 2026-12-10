"""Which Hermes home a process or an activity serves, and the profiles a root holds.

One parser per concept:

- `ProfileId.parse` is the only way to turn text into a profile name.
- `Home.at` is the only way to turn a home directory into `(root, profile)`. It reads the layout
  from the real path first, so every spelling the OS opens as one directory (`..`, `.`, repeated
  separators, a symlinked root, a symlinked `profiles/`, an alias link inside `profiles/`) gives one
  answer, and keeps the caller's spelling for display and for children's `HERMES_HOME`.
- `resolve()` is the only reader of `HERMES_HOME`, `-p`, the sticky `active_profile` file and the
  platform default.
- `ProfileStore` is the only enumerator of `profiles/` and the only reader of tombstones.

One process can serve many profiles (the gateway does): work done for a profile runs inside
`bind(home)`, and `current()` answers the bound home, else the process home.
"""

from __future__ import annotations

import contextlib
import contextvars
import enum
import os
import re
import sys
from collections.abc import Callable, Generator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Final, TypeVar

from hermes_core import fs, paths

T = TypeVar("T")

PROFILE_ID_RE: Final = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
RESERVED_NAMES: Final = frozenset({"hermes", "default", "test", "tmp", "root", "sudo"})
# A directory under profiles/ is a profile only when one of these claims it (a dangling symlinked
# marker still claims it). Cron heartbeats, log rotation and stale writers make dirs with none.
IDENTITY_MARKERS: Final = ("config.yaml", ".env", "SOUL.md", "profile.yaml", "auth.json", "state.db")
PROFILES_DIR: Final = "profiles"
# Beside the profile dirs, not inside one, so a stale mkdir or an rmtree cannot erase a record.
TOMBSTONE_DIR: Final = ".deleted"
STICKY_FILE: Final = "active_profile"
TOMBSTONE_INCOMPLETE: Final = b"incomplete\n"
TOMBSTONE_DELETED: Final = b"deleted\n"

NAME_RULE: Final = ("Use lowercase letters, numbers, '-' or '_', starting with a letter or number, "
                    "up to 64 characters")


class InvalidProfileName(ValueError):
    """Text that is not a profile name. The message suggests a valid one."""

    def __init__(self, raw: object, reason: str | None = None) -> None:
        if reason is None:
            suggestion = suggest_name(raw if isinstance(raw, str) else "")
            reason = (f"{raw!r} is not a valid profile name. {NAME_RULE} (for example: {suggestion}). "
                      f"Then run `hermes profile create {suggestion}`.")
        super().__init__(reason)
        self.raw = raw


class ProfileMissing(FileNotFoundError):
    """A requested profile has no live home. `from_sticky`: the name came from `active_profile`."""

    def __init__(self, profile: ProfileId, path: Path, message: str, *, from_sticky: bool) -> None:
        super().__init__(message)
        self.profile, self.path, self.from_sticky = profile, path, from_sticky


def suggest_name(raw: str) -> str:
    """A valid id derived from *raw* (`'My Work'` → `'my-work'`), `my-work` when nothing is usable."""
    candidate = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower()).strip("-_")[:64]
    return candidate if PROFILE_ID_RE.fullmatch(candidate) else "my-work"


@dataclass(frozen=True, slots=True)
class ProfileId:
    """A canonical profile name. `default` is the root's own profile, a value like any other.

    Construct with `parse()` (user text) or `entry()` (a directory name); the constructor itself
    accepts only canonical names."""

    name: str
    DEFAULT: ClassVar[ProfileId]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not PROFILE_ID_RE.fullmatch(self.name):
            raise InvalidProfileName(self.name)

    @classmethod
    def parse(cls, raw: object) -> ProfileId:
        """User text to a name: surrounding whitespace dropped, ASCII letters lowered. Non-str,
        empty, non-ASCII or otherwise invalid text raises `InvalidProfileName`. Reserved names
        parse (an old `profiles/hermes` must keep resolving); `ProfileStore.create` refuses them."""
        if not isinstance(raw, str):
            raise InvalidProfileName(raw, f"profile name must be a string, got {type(raw).__name__}: {raw!r}")
        text = raw.strip()
        if not text:
            raise InvalidProfileName(raw, "profile name cannot be empty")
        if not text.isascii():
            raise InvalidProfileName(raw)
        return cls(text.lower())

    @classmethod
    def entry(cls, name: str) -> ProfileId | None:
        """A directory entry's profile, or None. Only the exact canonical spelling counts: on a
        case-sensitive volume `profiles/Work` is not the home of `work`."""
        return cls(name) if PROFILE_ID_RE.fullmatch(name) else None

    @property
    def is_default(self) -> bool:
        return self.name == "default"

    def __str__(self) -> str:
        return self.name


ProfileId.DEFAULT = ProfileId("default")


def _key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _layout(path: str) -> tuple[str, ProfileId] | None:
    """`(root, id)` when *path* reads as `<root>/profiles/<id>` for a named id, else None."""
    parent, leaf = os.path.split(path)
    if os.path.basename(parent) != PROFILES_DIR:
        return None
    profile = ProfileId.entry(leaf)
    return None if profile is None or profile.is_default else (os.path.dirname(parent), profile)


def _classify(spelled: str) -> tuple[str, ProfileId]:
    """The root and profile of the home directory *spelled* (absolute, `..` applied).

    The spelling's own layout wins when it has one (a profile dir symlinked to another disk is
    still `<root>/profiles/<id>`), except that an alias link to another profile of the same root
    names that profile. Without a spelled layout, the real path's layout decides (a `profiles/`
    reached through a link under another name). Otherwise the home is its own root."""
    spelled_layout = _layout(spelled)
    real_layout = _layout(os.path.realpath(spelled))
    if spelled_layout is not None:
        root, profile = spelled_layout
        if real_layout is not None and _key(real_layout[0]) == _key(root):
            profile = real_layout[1]
        return root, profile
    if real_layout is not None:
        return real_layout
    return spelled, ProfileId.DEFAULT


@dataclass(frozen=True, slots=True)
class Home:
    """A profile home. `path` is the directory as spelled (absolute, `..` applied); `root` holds
    `profiles/` and is spelled the same way where the spelling shows it; `key` is the identity
    every lock, cache and registry keys by (the normalized real path, fixed at construction)."""

    root: Path
    profile: ProfileId
    path: Path
    key: str = field(compare=False)

    @classmethod
    def at(cls, path: str | os.PathLike[str], *, cwd: str | None = None) -> Home:
        """The home whose directory is *path*, taken literally (no `~` or `$VAR` expansion)."""
        spelled = paths.apply_pardir(os.fspath(path), cwd)
        root, profile = _classify(spelled)
        return cls(Path(root), profile, Path(spelled), _key(spelled))

    @classmethod
    def of(cls, root: str | os.PathLike[str], profile: ProfileId) -> Home:
        """*profile*'s home under *root*: the root itself for `default`."""
        root_path = Path(os.fspath(root))
        path = root_path if profile.is_default else root_path / PROFILES_DIR / profile.name
        return cls(root_path, profile, path, _key(str(path)))

    @property
    def store(self) -> ProfileStore:
        return ProfileStore(self.root)

    def __fspath__(self) -> str:
        return str(self.path)

    def __truediv__(self, other: str | os.PathLike[str]) -> Path:
        return self.path / other


class Tomb(enum.Enum):
    """The `profiles/.deleted/<name>` record."""

    NONE = "none"
    INCOMPLETE = "incomplete"   # a delete or rename is under way or was interrupted
    DELETED = "deleted"         # the delete finished


class ProfileState(enum.Enum):
    LIVE = "live"                            # a directory with identity, no record
    ABSENT = "absent"                        # nothing there, no record
    SHELL = "shell"                          # a directory with no identity and no record
    RETIRED = "retired"                      # a record and no directory
    DELETE_INCOMPLETE = "delete_incomplete"  # a record and the files a delete or rename left
    RETIRED_SHELL = "retired_shell"          # a finished delete's record and a stale writer's empty dir


@dataclass(frozen=True, slots=True)
class ProfileStore:
    """The profiles of one root."""

    root: Path

    @property
    def profiles_dir(self) -> Path:
        return self.root / PROFILES_DIR

    def home(self, profile: ProfileId) -> Home:
        return Home.of(self.root, profile)

    def tombstone_path(self, profile: ProfileId) -> Path:
        return self.profiles_dir / TOMBSTONE_DIR / profile.name

    def tomb(self, profile: ProfileId) -> Tomb:
        record = self.tombstone_path(profile)
        if not os.path.lexists(record):
            return Tomb.NONE
        try:  # only a record that reads as a finished delete is one: anything else is unfinished
            return Tomb.DELETED if record.read_bytes().strip() == TOMBSTONE_DELETED.strip() else Tomb.INCOMPLETE
        except OSError:
            return Tomb.INCOMPLETE

    def state(self, profile: ProfileId) -> ProfileState:
        if profile.is_default:
            return ProfileState.LIVE
        home = self.profiles_dir / profile.name
        tomb = self.tomb(profile)
        if not home.is_dir():
            return ProfileState.ABSENT if tomb is Tomb.NONE else ProfileState.RETIRED
        identity = has_identity(home)
        if tomb is Tomb.NONE:
            return ProfileState.LIVE if identity else ProfileState.SHELL
        if identity or tomb is Tomb.INCOMPLETE:
            return ProfileState.DELETE_INCOMPLETE
        return ProfileState.RETIRED_SHELL

    def profiles(self, include: frozenset[ProfileState] = frozenset({ProfileState.LIVE})) -> list[ProfileId]:
        """Named profiles (never `default`) whose state is in *include*, sorted. An entry is a
        profile only under its canonical name and only if it is not an alias link to another
        profile of this root. A missing `profiles/` is empty; other `OSError`s are raised."""
        try:
            names = sorted(os.listdir(self.profiles_dir))
        except FileNotFoundError:
            return []
        found = []
        for name in names:
            profile = ProfileId.entry(name)
            if profile is None or profile.is_default:
                continue
            home = Home.at(self.profiles_dir / name)
            if home.profile != profile:
                continue
            if self.state(profile) in include:
                found.append(profile)
        return found

    def read_sticky(self) -> str | None:
        """The name `active_profile` holds (BOM and CRLF tolerated), None when absent, empty,
        unreadable or not text."""
        try:
            raw = (self.root / STICKY_FILE).read_bytes()
            text = fs.decode_text(raw, strict=True).strip()
        except (OSError, UnicodeDecodeError):
            return None
        return text or None

    def write_sticky(self, profile: ProfileId) -> None:
        """Make *profile* the sticky one: `default` removes the file."""
        path = self.root / STICKY_FILE
        if profile.is_default:
            path.unlink(missing_ok=True)
            return
        self.root.mkdir(parents=True, exist_ok=True)
        fs.atomic_write(path, profile.name + "\n")

    def mark(self, profile: ProfileId, tomb: Tomb) -> None:
        """Write *profile*'s record (`Tomb.NONE` removes it)."""
        record = self.tombstone_path(profile)
        if tomb is Tomb.NONE:
            record.unlink(missing_ok=True)
            return
        record.parent.mkdir(parents=True, exist_ok=True)
        fs.atomic_write(record, TOMBSTONE_DELETED if tomb is Tomb.DELETED else TOMBSTONE_INCOMPLETE)


def has_identity(home: str | os.PathLike[str]) -> bool:
    base = os.fspath(home)
    return any(os.path.isfile(p) or os.path.islink(p) for p in (os.path.join(base, m) for m in IDENTITY_MARKERS))


# --- resolving the process home ------------------------------------------------------------


def platform_default(environ: Mapping[str, str], *, windows: bool = sys.platform == "win32") -> Path:
    """The home a process with *environ* uses when `HERMES_HOME` is unset: `~/.hermes` (POSIX) or
    `%LOCALAPPDATA%\\hermes` (Windows, else `~\\AppData\\Local\\hermes`), plus the literal
    `HERMES_DATA_DIR_SUFFIX`. Raises `LookupError` when *environ* names no account home."""
    suffix = environ.get("HERMES_DATA_DIR_SUFFIX", "")
    if windows:
        names = {key.upper(): value for key, value in environ.items()}
        local = names.get("LOCALAPPDATA", "").strip()
        if local:
            return Path(local) / ("hermes" + suffix)
    account = paths.user_home(environ, nt=windows)
    if account is None:
        raise LookupError("no account home in the environment")
    if windows:
        return Path(account) / "AppData" / "Local" / ("hermes" + suffix)
    return Path(account.rstrip("/") or "/") / (".hermes" + suffix)


def _sudo_invoker_root(environ: Mapping[str, str]) -> Path | None:
    """The invoking user's `~/.hermes` when this process is root under sudo (sudo drops
    HERMES_HOME and sets HOME=/root, but the profile store belongs to SUDO_USER)."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return None
    user = environ.get("SUDO_USER", "").strip()
    if not user or user == "root":
        return None
    try:
        import pwd

        return Path(pwd.getpwnam(user).pw_dir) / ".hermes"
    except (ImportError, KeyError):
        return None


def _missing_message(store: ProfileStore, profile: ProfileId, *, from_sticky: bool) -> str:
    if from_sticky:
        return f"Saved profile '{profile}' no longer exists. Switch back with: hermes profile use default"
    if store.state(profile) is ProfileState.DELETE_INCOMPLETE:
        return delete_incomplete_message(profile, store.profiles_dir / profile.name)
    return f"Profile '{profile}' does not exist. Create it with: hermes profile create {profile}"


def delete_incomplete_message(profile: ProfileId, home: Path) -> str:
    return (f"Deletion of profile '{profile}' did not finish: {home} still holds its files. "
            f"Keep it with `hermes profile rename {profile} <new-name>`, or finish deleting it with "
            f"`hermes profile delete {profile}`.")


def env_home_path(environ: Mapping[str, str], *, cwd: str | None = None) -> Path:
    """The home directory `HERMES_HOME` names, as spelled: `~` and `$VAR` expanded from *environ*,
    made absolute against *cwd*, `..` applied; the platform default when it is unset. Lexical
    except for a `..` after a symlink, so it is cheap enough for every call."""
    raw = environ.get("HERMES_HOME", "").strip()
    if not raw:
        return platform_default(environ)
    nt = os.name == "nt"
    return Path(paths.apply_pardir(paths.expand_user(paths.expand_vars(raw, environ, nt=nt), environ, nt=nt), cwd))


def env_home(environ: Mapping[str, str], *, cwd: str | None = None) -> Home:
    """The home `env_home_path` names. No `-p`, no sticky file."""
    return Home.at(env_home_path(environ, cwd=cwd))


def resolve(environ: Mapping[str, str], argv_profile: str | None = None, *, sticky: bool = True,
            cwd: str | None = None) -> Home:
    """The home a `hermes` process started with *environ* and `-p argv_profile` runs in.

    - `HERMES_HOME` names a home (else the platform default). A profile home there is trusted
      as-is unless `-p` names another profile.
    - `-p NAME` selects `NAME` under that home's root (`default` is the root itself).
    - Without `-p`, and when *sticky* (the CLI passes False for supervised gateways, the s6 slot
      and the desktop SSH backend), a root-shaped home follows `<root>/active_profile`.
    - A named profile must be live; under sudo the invoking user's store is tried next.

    Raises `InvalidProfileName` and `ProfileMissing` (`from_sticky` set when the name came from
    the sticky file, so the CLI can offer its recovery path)."""
    home = env_home(environ, cwd=cwd)
    if argv_profile is None:
        requested = home.store.read_sticky() if sticky and home.profile.is_default else None
        if requested is None:
            return home
        from_sticky = True
    else:
        requested, from_sticky = argv_profile, False
    profile = ProfileId.parse(requested)
    store = home.store
    if profile.is_default:
        return store.home(profile)
    if store.state(profile) is ProfileState.LIVE:
        return store.home(profile)
    sudo_root = _sudo_invoker_root(environ)
    if sudo_root is not None and ProfileStore(sudo_root).state(profile) is ProfileState.LIVE:
        return Home.of(sudo_root, profile)
    raise ProfileMissing(profile, store.profiles_dir / profile.name,
                         _missing_message(store, profile, from_sticky=from_sticky), from_sticky=from_sticky)


# --- the bound home ------------------------------------------------------------------------

_BOUND: contextvars.ContextVar[Home | None] = contextvars.ContextVar("hermes_core.home", default=None)
_PROCESS: Home | None = None


def set_process_home(home: Home | None) -> None:
    """Pin the home this process serves as its own (an entry point calls this once, after
    `resolve()`). None returns to deriving it from the environment."""
    global _PROCESS
    _PROCESS = home


def process_home() -> Home:
    """The pinned process home, else the one `os.environ` names now. Never cached by text: a
    relative or `~` spelling, or a link retargeted since, is read as it stands at this call."""
    return _PROCESS if _PROCESS is not None else env_home(os.environ)


def bound() -> Home | None:
    """The home bound in this context, or None."""
    return _BOUND.get()


def current() -> Home:
    """The home bound in this context, else the process home."""
    return _BOUND.get() or process_home()


@contextlib.contextmanager
def bind(home: Home) -> Generator[Home]:
    """Serve *home* for the duration of the block, in this context only (threads started inside
    the block do not inherit it; hand work to them through `carry()`)."""
    token = _BOUND.set(home)
    try:
        yield home
    finally:
        _BOUND.reset(token)


def carry(fn: Callable[..., T]) -> Callable[..., T]:
    """*fn* wrapped to run in a copy of the caller's context, so a thread or executor that runs it
    serves the caller's bound home."""
    context = contextvars.copy_context()

    def run(*args: object, **kwargs: object) -> T:
        return context.copy().run(fn, *args, **kwargs)

    return run
