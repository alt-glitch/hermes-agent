"""Which Hermes home a process or an activity serves, and the profiles a root holds.

One parser per concept:

- `ProfileId.parse` is the only way to turn text into a profile name.
- `Home.at` is the only way to turn a home directory into `(root, profile)`. It reads the layout
  from the real path first, so every spelling the OS opens as one directory (`..`, `.`, repeated
  separators, a symlinked root, a symlinked `profiles/`, an alias link inside `profiles/`) gives one
  answer, and keeps the caller's spelling for display and for children's `HERMES_HOME`.
- `resolve()` is the only reader of `HERMES_HOME`, `-p`, the sticky `active_profile` file and the
  platform default.
- `ProfileStore` is the only enumerator of `profiles/`, the only reader and writer of tombstones,
  and the only code that creates, deletes or renames a profile home.
- `Home.mkdir` is how a writer makes directories in a home. It never creates a named profile's
  home directory itself, so a writer still holding a home that was deleted or renamed away gets
  `FileNotFoundError` instead of bringing the name back, with no check-then-act window.

One process can serve many profiles (the gateway does): work done for a profile runs inside
`bind(home)`, and `current()` answers the bound home, else the process home.
"""

import contextlib
import contextvars
import enum
import errno
import os
import re
import stat
import sys
import time
import weakref
from collections.abc import Callable, Generator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Final, NamedTuple, TypeVar

if TYPE_CHECKING:
    from hermes.core.scope import BoundSecrets, Scope

from hermes.core import fs, paths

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


class ProfileExists(FileExistsError):
    """The name is taken (a live profile, an unfinished delete, or files with no identity)."""


class ProfileRetired(FileNotFoundError):
    """A writer reached a named home that is missing, deleted or being deleted or renamed."""


def suggest_name(raw: str) -> str:
    """A valid id derived from *raw* (`'My Work'` → `'my-work'`), `my-work` when nothing is usable."""
    candidate = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower()).strip("-_")[:64]
    return candidate if PROFILE_ID_RE.fullmatch(candidate) else "my-work"


class _Value:
    """An immutable value compared by `_fields` (dataclasses cost ~5 ms to import on every start)."""

    __slots__ = ()
    _fields: ClassVar[tuple[str, ...]] = ()
    _compared: ClassVar[tuple[str, ...]] = ()

    def _init(self, **values: Any) -> None:
        for name, value in values.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"cannot assign to field {name!r}")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"cannot delete field {name!r}")

    def _key(self) -> tuple[object, ...]:
        return tuple(getattr(self, name) for name in self._compared or self._fields)

    def __eq__(self, other: object) -> bool:
        return other.__class__ is self.__class__ and self._key() == other._key()  # type: ignore[attr-defined]

    def __hash__(self) -> int:
        return hash(self._key())

    def __repr__(self) -> str:
        shown = ", ".join(f"{name}={getattr(self, name)!r}" for name in self._fields)
        return f"{type(self).__name__}({shown})"


class ProfileId(_Value):
    """A canonical profile name. `default` is the root's own profile, a value like any other.

    Construct with `parse()` (user text) or `entry()` (a directory name); the constructor itself
    accepts only canonical names."""

    __slots__ = ("name",)
    _fields = ("name",)
    name: str
    DEFAULT: ClassVar[ProfileId]

    def __init__(self, name: str) -> None:
        if not isinstance(name, str) or not PROFILE_ID_RE.fullmatch(name):
            raise InvalidProfileName(name)
        self._init(name=name)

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


def home_key(path: str) -> str:
    """The identity a home is keyed by: its normalized real path."""
    return _classified(path)[2] if os.path.isabs(path) else _key(path)


def _key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _layout(path: str) -> tuple[str, ProfileId] | None:
    """`(root, id)` when *path* reads as `<root>/profiles/<id>` for a named id, else None."""
    parent, leaf = os.path.split(path)
    if os.path.basename(parent) != PROFILES_DIR:
        return None
    profile = ProfileId.entry(leaf)
    return None if profile is None or profile.is_default else (os.path.dirname(parent), profile)


def _classify(spelled: str) -> tuple[str, ProfileId, str]:
    """The root and profile of the home directory *spelled* (absolute, `..` applied), and its key
    (the normalized real path).

    The spelling's own layout wins when it has one (a profile dir symlinked to another disk is
    still `<root>/profiles/<id>`), except that an alias link to another profile of the same root
    names that profile. Without a spelled layout, the real path's layout decides (a `profiles/`
    reached through a link under another name). Otherwise the home is its own root."""
    real = os.path.realpath(spelled)
    key = os.path.normcase(real)
    spelled_layout = _layout(spelled)
    if real == spelled:  # no link on the way: one layout
        return (*spelled_layout, key) if spelled_layout is not None else (spelled, ProfileId.DEFAULT, key)
    real_layout = _layout(real)
    if spelled_layout is not None:
        root, profile = spelled_layout
        # real_layout's root is a prefix of a real path, so it is already real.
        if real_layout is not None and os.path.normcase(real_layout[0]) == _key(root):
            profile = real_layout[1]
        return root, profile, key
    if real_layout is not None:
        return (*real_layout, key)
    return spelled, ProfileId.DEFAULT, key


# Classifications by absolute spelling, each with the (st_dev, st_ino) the spelling opened when it
# was made. A hit costs one stat instead of a realpath walk (registries ask for the process home's
# key thousands of times per command). The stat is the validation: a retargeted link or a replaced
# directory opens another inode, so the answer is never stale the way a memo keyed only by the
# spelling was (PP-02). A path that does not exist is never remembered.
_CLASSIFIED: dict[str, tuple[int, int, tuple[str, ProfileId, str]]] = {}


def _classified(spelled: str) -> tuple[str, ProfileId, str]:
    try:
        st = os.stat(spelled)
    except (OSError, ValueError):
        return _classify(spelled)
    hit = _CLASSIFIED.get(spelled)
    if hit is not None and hit[0] == st.st_dev and hit[1] == st.st_ino:
        return hit[2]
    found = _classify(spelled)
    if len(_CLASSIFIED) >= 256:
        _CLASSIFIED.clear()
    _CLASSIFIED[spelled] = (st.st_dev, st.st_ino, found)
    return found


class Home(_Value):
    """A profile home. `path` is the directory as spelled (absolute, `..` applied); `root` holds
    `profiles/` and is spelled the same way where the spelling shows it; `key` is the identity
    every lock, cache and registry keys by (the normalized real path, fixed at construction)."""

    __slots__ = ("key", "path", "profile", "root")
    _fields = ("root", "profile", "path", "key")
    _compared = ("root", "profile", "path")
    root: Path
    profile: ProfileId
    path: Path
    key: str

    def __init__(self, root: Path, profile: ProfileId, path: Path, key: str) -> None:
        self._init(root=root, profile=profile, path=path, key=key)

    @classmethod
    def at(cls, path: str | os.PathLike[str], *, cwd: str | None = None) -> Home:
        """The home whose directory is *path*, taken literally (no `~` or `$VAR` expansion)."""
        spelled = paths.apply_pardir(os.fspath(path), cwd)
        root, profile, key = _classified(spelled)
        return cls(Path(root), profile, Path(spelled), key)

    @classmethod
    def of(cls, root: str | os.PathLike[str], profile: ProfileId) -> Home:
        """*profile*'s home under *root*: the root itself for `default`."""
        root_path = Path(os.fspath(root))
        path = root_path if profile.is_default else root_path / PROFILES_DIR / profile.name
        return cls(root_path, profile, path, _key(str(path)))

    @property
    def store(self) -> ProfileStore:
        return ProfileStore(self.root)

    def has_linked_history(self) -> bool:
        """An alias can be served, but a rename must not rewrite another profile's history."""
        state = self.path / "state.db"
        return self.path.is_symlink() or state.is_symlink() or (state.exists() and state.stat().st_nlink > 1)

    def __fspath__(self) -> str:
        return str(self.path)

    def __truediv__(self, other: str | os.PathLike[str]) -> Path:
        return self.path / other

    def mkdir(self, *parts: str, make: Callable[[str], object] | None = None) -> Path:
        """Make the directory *parts* below this home, with its missing parents, and return it as
        spelled. A root or custom home is created as needed. A named profile's home never is: it
        must exist and carry no tombstone, and the walk creates the leaf first and climbs only to
        the home, so a delete or rename that lands at any moment leaves its name gone
        (`ProfileRetired`). A `..` part is walked as `mkdir` walks it (the component before it is
        created); the result must still lie below the home. *make* creates one directory and
        accepts an existing one (default `make_dir`; the Windows elevated-ACL grant passes its own)."""
        make = make or make_dir
        home = os.path.normpath(self.path)
        target = os.path.join(home, *(p for part in parts for p in part.replace(os.sep, "/").split("/")
                                      if p and p != "."))
        applied = paths.apply_pardir(target)
        if not paths.contains(home, applied):
            raise ValueError(f"{os.path.join(*parts) if parts else ''!r} is not below {home}")
        if self.profile.is_default:
            make_dir(target, parents=True)
            return Path(target)
        if self.store.tomb(self.profile) is not Tomb.NONE or not os.path.lexists(home):
            raise ProfileRetired(errno.ENOENT, f"Named profile home does not exist: {home}. Create the profile "
                                 "explicitly before using it.", home)
        if os.path.normcase(applied) == os.path.normcase(home):
            if not os.path.isdir(home):
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), home)
            return Path(home)
        self._mkdir_below(home, target, make)
        return Path(target)

    def _mkdir_below(self, home: str, target: str, make: Callable[[str], object]) -> None:
        try:
            make(target)
        except FileNotFoundError:
            parent = os.path.dirname(target)
            if parent == home:
                raise ProfileRetired(errno.ENOENT, f"Named profile home does not exist: {home}. Create the "
                                     "profile explicitly before using it.", home) from None
            self._mkdir_below(home, parent, make)
            if os.path.basename(target) != os.pardir:  # `x/..` is the dir the walk just reached
                make(target)


def make_dir(path: str, *, parents: bool = False) -> None:
    """`mkdir` that accepts an existing directory."""
    try:
        if parents:
            os.makedirs(path, exist_ok=True)
        else:
            os.mkdir(path)
    except FileExistsError:
        if not os.path.isdir(path):
            raise


# What a home holds once anything ran in it; parents come before their children.
SKELETON: Final = ("cron", "sessions", "logs", "logs/curator", "memories", "pairing", "hooks", "image_cache",
                   "audio_cache", "skills")


def initialize(home: str | os.PathLike[str], soul: str, *, seeded: frozenset[str] = frozenset()) -> None:
    """Give the home directory *home* its layout: the `SKELETON` folders and the home owner-only,
    and SOUL.md holding *soul* when it is missing, a link that cannot hold a file, or a text Hermes
    seeded earlier that the user never changed (*seeded*, compared with ends trimmed). Idempotent.
    Behind a symlink at or below the home the operator owns the permissions, so none change there."""
    base = Path(os.fspath(home))
    secure = not base.is_symlink()
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    for part in (".", *SKELETON):
        folder = base / part
        if part != ".":
            make_dir(str(folder))
        if secure and not folder.is_symlink() and stat.S_IMODE(folder.stat().st_mode) != 0o700:
            os.chmod(folder, 0o700)
    _seed(base / "SOUL.md", soul, seeded)


def _seed(path: Path, text: str, seeded: frozenset[str]) -> None:
    def trimmed(value: str) -> str:
        return value.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿").strip()

    try:
        current = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        current = None
    except (OSError, UnicodeDecodeError):
        if not path.is_symlink() or os.path.exists(path):
            return  # a file the user owns that this process cannot read: theirs to fix
        current = None
    if current is not None and trimmed(current) not in {trimmed(s) for s in seeded}:
        return
    if path.is_symlink() and not os.path.exists(path):
        path.unlink(missing_ok=True)  # cyclic or dangling: the seed replaces the link, never writes through it
    fs.atomic_write(path, text, mode=0o600)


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


class ProfileStore(_Value):
    """The profiles of one root."""

    __slots__ = ("root",)
    _fields = ("root",)
    root: Path

    def __init__(self, root: Path) -> None:
        self._init(root=root)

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
        profile only under its canonical name. An alias link to another profile of this root is
        listed under its own name too: the same profile served under a second name, as users made
        it (a spelling through it still names the profile it opens, `Home.at`). A missing
        `profiles/` is empty; other `OSError`s (a denied folder) are raised."""
        try:
            names = sorted(entry.name for entry in self.profiles_dir.iterdir())
        except FileNotFoundError:
            return []
        found = []
        for name in names:
            profile = ProfileId.entry(name)
            if profile is not None and not profile.is_default and self.state(profile) in include:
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

    def _record_finished(self, profile: ProfileId) -> None:
        """Rewrite an existing record as a finished delete. Never creates one (no `O_CREAT`): a
        same-name create in another process may have cleared it, and the name is that profile's."""
        try:
            fd = os.open(self.tombstone_path(profile), os.O_WRONLY | os.O_TRUNC)
        except FileNotFoundError:
            return
        try:
            os.write(fd, TOMBSTONE_DELETED)
        finally:
            os.close(fd)

    def retarget_sticky(self, old: ProfileId, new: ProfileId) -> bool:
        """Point `active_profile` at *new* if it names *old*; True when it did."""
        sticky = self.read_sticky()
        try:
            named = ProfileId.parse(sticky) if sticky else ProfileId.DEFAULT
        except InvalidProfileName:
            return False
        if named != old:
            return False
        self.write_sticky(new)
        return True

    def _taken(self, profile: ProfileId) -> ProfileExists:
        path = self.profiles_dir / profile.name
        state = self.state(profile)
        if state is ProfileState.DELETE_INCOMPLETE:
            return ProfileExists(delete_incomplete_message(profile, path))
        if state is ProfileState.SHELL:
            return ProfileExists(f"Cannot create profile '{profile}': {path} exists but carries no profile identity "
                                 "file, so it is not listed as a profile. Move or remove that directory first.")
        return ProfileExists(f"A profile named '{profile}' already exists. Switch to it with `hermes profile use "
                             f"{profile}`, see all profiles with `hermes profile list`, or choose a different name.")

    def create(self, profile: ProfileId, build: Callable[[Path], None]) -> Home:
        """Bring *profile* into being: *build* fills a hidden staging directory on the same
        filesystem, which is published with one rename, so no reader ever sees a half-built home.
        A name with a live home, an unfinished delete or identity-less files is taken
        (`ProfileExists`); the empty shell a stale writer left after a finished delete is replaced
        only after its gateway lets go. The record is cleared just before the
        publish, so a build that fails leaves a deleted name deleted."""
        if profile.is_default:
            raise ValueError("Cannot create a profile named 'default': it is the built-in profile.")
        home = self.home(profile)
        state = self.state(profile)
        if state in (ProfileState.LIVE, ProfileState.DELETE_INCOMPLETE, ProfileState.SHELL):
            raise self._taken(profile)
        # Only profile publication needs process leases. Keep ordinary home resolution lightweight.
        from hermes.core import liveness

        if state is ProfileState.RETIRED_SHELL:
            if liveness.gateway(home.path) is not None:
                raise ProfileExists(f"Cannot create profile '{profile}': a running gateway still owns {home.path}")
            remove_tree(home.path)
        staging = self.profiles_dir / f".{profile.name}.staging-{os.getpid()}-{os.urandom(4).hex()}"
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        try:
            staging.mkdir()
            build(staging)
            # A rename can still have to roll the directory back if rekeying
            # its conversations fails. Neither name is free until it settles.
            if liveness.changing(home):
                raise ProfileExists(f"Profile '{profile}' is being changed. Try again.")
            self.mark(profile, Tomb.NONE)
            self._publish(staging, home.path, profile)
        except BaseException:
            import shutil  # only creating, deleting or renaming a profile needs it; every CLI run imports this module

            shutil.rmtree(staging, ignore_errors=True)
            raise
        return home

    def _publish(self, source: Path, target: Path, profile: ProfileId) -> None:
        try:
            source.rename(target)
        except OSError as error:
            lost = isinstance(error, FileExistsError) or error.errno in (errno.ENOTEMPTY, errno.EEXIST) or (
                isinstance(error, PermissionError) and sys.platform == "win32" and os.path.lexists(target))
            if lost:  # another create, import or rename published this name first
                raise self._taken(profile) from error
            raise

    def delete(self, profile: ProfileId, *, prepare: Callable[[Home], None] | None = None) -> None:
        """Delete *profile*'s home. The record is written as unfinished first, so from then on no
        writer can rebuild the home and no listing serves it; `active_profile` naming it falls back
        to `default`. *prepare* (stopping the runtimes that hold the home) runs next; then the tree
        is removed and the record rewritten as finished. A failure in either step leaves the
        delete unfinished: listed as such, and finished by deleting again."""
        if profile.is_default:
            raise ValueError("Cannot delete the default profile.")
        home = self.home(profile)
        if not home.path.is_dir():
            raise ProfileMissing(profile, home.path, f"No profile named '{profile}'. See your profiles with: "
                                 "hermes profile list", from_sticky=False)
        self.mark(profile, Tomb.INCOMPLETE)
        self.retarget_sticky(profile, ProfileId.DEFAULT)
        if prepare is not None:
            prepare(home)
        remove_tree(home.path)
        self._record_finished(profile)

    def rename(self, old: ProfileId, new: ProfileId, *, prepare: Callable[[Home], None] | None = None) -> Home:
        """Move *old*'s home to *new*. *old*'s record is written as unfinished before the move and
        stays (a writer still holding the old home can never rebuild it; `create` may bring the
        name back). A move that does not land gives the name back, unless it was already an
        unfinished delete or a racing delete took the home. `active_profile` follows the move."""
        if old.is_default or new.is_default:
            raise ValueError("The default profile cannot be renamed or replaced.")
        source, target = self.home(old), self.home(new)
        if not source.path.is_dir():
            raise ProfileMissing(old, source.path, f"No profile named '{old}'. See your profiles with: "
                                 "hermes profile list", from_sticky=False)
        if os.path.lexists(target.path):
            raise self._taken(new)
        unfinished = self.tomb(old) is not Tomb.NONE
        identity = source.path.lstat()
        moved = False
        try:
            self.mark(old, Tomb.INCOMPLETE)
            if prepare is not None:
                prepare(source)
            self._publish(source.path, target.path, new)
            moved = True
        finally:
            if not moved:  # an interrupt after the rename landed: FAT/CIFS may change the dir id
                with contextlib.suppress(OSError):
                    moved = os.path.samestat(target.path.lstat(), identity)
            if moved:
                self.mark(new, Tomb.NONE)
            elif not unfinished and source.path.is_dir():
                self.mark(old, Tomb.NONE)
        self.retarget_sticky(old, new)
        return target


def refuses_mkdir(path: str, root: str | os.PathLike[str]) -> bool:
    """`os.mkdir(path)` would bring back a named profile home of *root* that a delete or rename
    retired: *path* is `<root>/profiles/<name>` in any spelling the OS opens as that directory
    (`..`, a symlinked root, case on a case-insensitive volume), nothing is there, and the name
    has a record. For code that still calls `os.mkdir` directly instead of `Home.mkdir`; called
    on every mkdir, so the common case returns after one substring test."""
    if "profiles" not in path.lower():
        return False
    spelled = paths.apply_pardir(path)
    parent, name = os.path.split(spelled)
    if os.path.basename(parent).lower() != PROFILES_DIR or name.startswith(".") or os.path.lexists(spelled):
        return False
    try:
        profile = ProfileId.parse(name)
        store = ProfileStore(Path(os.fspath(root)))
        return os.path.samefile(parent, store.profiles_dir) and store.tomb(profile) is not Tomb.NONE
    except (InvalidProfileName, OSError, ValueError):
        return False


def remove_tree(path: Path) -> None:
    """`rmtree` that clears read-only bits and retries briefly: a process stopped a moment ago can
    still land a write (SQLite `-wal`, a temp file) after the walk passed its directory."""

    def make_writable(function: Callable[..., object], target: str, error: object) -> None:
        """Add the owner's write bit to the entry and its parent on `PermissionError` (read-only
        copies such as a Nix store tree), then retry; any other error propagates."""
        exc = error[1] if isinstance(error, tuple) else error  # onerror (3.11) passes exc_info
        if not isinstance(exc, PermissionError):
            raise exc if isinstance(exc, BaseException) else OSError(target)
        for entry in (target, os.path.dirname(target)):
            with contextlib.suppress(OSError):
                os.chmod(entry, os.stat(entry).st_mode | stat.S_IWUSR)
        function(target)

    import shutil  # off the import path of every CLI run

    for attempt in range(3):
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=make_writable)
            else:
                shutil.rmtree(path, onerror=make_writable)
            return
        except FileNotFoundError:
            return
        except OSError:
            if not os.path.lexists(path):
                return
            if attempt == 2:
                raise
            time.sleep(0.3 * (attempt + 1))


# Files a Hermes root carries; a `profiles/` dir under anything else (a project's own) is not ours.
ROOT_MARKERS: Final = ("config.yaml", ".env", "state.db")


def is_hermes_root(root: str | os.PathLike[str]) -> bool:
    """*root* provably holds Hermes profiles: the platform default's name, a root marker, a
    tombstone dir (only a profile delete makes one), or this process's own root."""
    base = os.fspath(root)
    if os.path.basename(base) == ".hermes" or os.path.isdir(os.path.join(base, PROFILES_DIR, TOMBSTONE_DIR)):
        return True
    if any(os.path.exists(os.path.join(base, marker)) for marker in ROOT_MARKERS):
        return True
    try:
        return os.path.samefile(base, process_home().root)
    except (OSError, ValueError):
        return False


def owning_profile_home(path: str | os.PathLike[str]) -> Path | None:
    """The named profile home *path* is or lies under, spelled as *path* spells it, else None.
    The `profiles/` it sits in must belong to a Hermes root (`is_hermes_root`); a default home
    (`.hermes`) ends the walk, so a coincidental `profiles/` below it is not a root."""
    candidate = paths.apply_pardir(os.fspath(path))
    while True:
        parent = os.path.dirname(candidate)
        if os.path.basename(parent) == PROFILES_DIR or os.path.islink(candidate):
            found = Home.at(candidate)
            if (not found.profile.is_default and os.path.normcase(str(found.path)) == os.path.normcase(candidate)
                    and is_hermes_root(found.root)):
                return found.path
        if parent == candidate or os.path.basename(candidate) == ".hermes":
            return None
        candidate = parent


def has_servable_identity(home: str | os.PathLike[str]) -> bool:
    """Stricter than `has_identity`: a profile a host should change its own posture for. The empty
    `.env` a crashed create leaves is enough to list a profile, not to count it as a tenant."""
    base = os.fspath(home)
    for marker in IDENTITY_MARKERS:
        path = os.path.join(base, marker)
        if os.path.islink(path):
            return True
        try:
            if os.path.isfile(path) and (marker != ".env" or os.path.getsize(path) > 0):
                return True
        except OSError:
            continue
    return False


def has_identity(home: str | os.PathLike[str]) -> bool:
    base = os.fspath(home)
    return any(os.path.isfile(p) or os.path.islink(p) for p in (os.path.join(base, m) for m in IDENTITY_MARKERS))


# --- resolving the process home ------------------------------------------------------------


def account_home(environ: Mapping[str, str]) -> Path:
    """The account's home directory, what `~` means: `HOME` from *environ* (`USERPROFILE`, then
    `HOMEDRIVE`+`HOMEPATH` on Windows; an empty one names nothing), else the password
    database's entry for this user, else the root. One answer for every package above the kernel,
    read from the environment it was handed, never from the process's own (`Path.home()` reads
    `os.environ`)."""
    return Path(paths.user_home(environ) or paths.user_home({}) or "/")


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


def sudo_invoker_root(environ: Mapping[str, str]) -> Path | None:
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
    sudo_root = sudo_invoker_root(environ)
    if sudo_root is not None and ProfileStore(sudo_root).state(profile) is ProfileState.LIVE:
        return Home.of(sudo_root, profile)
    raise ProfileMissing(profile, store.profiles_dir / profile.name,
                         _missing_message(store, profile, from_sticky=from_sticky), from_sticky=from_sticky)


# --- the bound home ------------------------------------------------------------------------
#
# The home, the scope it serves, its secret mapping and its terminal policy are ONE immutable
# `Binding` in one context variable, so they cannot drift apart. A push is one change to that
# value; a pop removes its change and replays the later ones, dropping any made inside a scope
# the result no longer has. An out-of-order, repeated or stale pop therefore lands on a state
# whole pushes produce, never one profile's home next to another's secrets.


class Binding(NamedTuple):
    """Everything the current activity's profile state is read from. `home`: the bound home
    (None: the process home). `secrets`: the secret mapping (None: `os.environ` semantics).
    `terminal`: the terminal policy or refusal (None: process env), opaque here."""

    scope: Scope | None = None
    home: Home | None = None
    secrets: BoundSecrets | None = None
    terminal: object = None


_EMPTY: Final = Binding()


class _Change:
    """One `push`: the fields it set, the scope it was made in (its owner), and a weak reference
    to its token. A change whose token is gone can never be popped, so it is permanent."""

    __slots__ = ("fields", "owner", "token")

    def __init__(self, fields: dict[str, object], owner: Scope | None) -> None:
        self.fields, self.owner = fields, owner
        self.token: Callable[[], BindToken | None] = lambda: None

    def resettable(self) -> bool:
        return self.token() is not None


class _Node(NamedTuple):
    state: Binding
    change: _Change
    parent: _Node | None


_STATE: contextvars.ContextVar[_Node | None] = contextvars.ContextVar("hermes.core.binding", default=None)
_PROCESS: Home | None = None


class BindToken:
    """Undoes one `push`; usable as a context manager. Popping twice, or after the change was
    already removed (its owning scope was popped), does nothing."""

    __slots__ = ("__weakref__", "_change")

    def __init__(self, change: _Change) -> None:
        self._change = change
        change.token = weakref.ref(self)

    def reset(self) -> None:
        pop(self)

    def __enter__(self) -> BindToken:
        return self

    def __exit__(self, *_exc: object) -> None:
        pop(self)


def binding() -> Binding:
    node = _STATE.get()
    return node.state if node is not None else _EMPTY


def _fold(node: _Node | None) -> _Node | None:
    """Merge every run of adjacent changes that can no longer be popped and share an owner into
    one: they are permanent and replay together, so a caller that discards its tokens keeps the
    chain as long as the number of live tokens, not the number of calls."""
    chain: list[_Node] = []
    while node is not None:
        chain.append(node)
        node = node.parent
    rebuilt: _Node | None = None
    folded = False
    for current_node in reversed(chain):
        below = rebuilt
        if (below is not None and not current_node.change.resettable() and not below.change.resettable()
                and current_node.change.owner is below.change.owner):
            merged = _Change({**below.change.fields, **current_node.change.fields}, current_node.change.owner)
            rebuilt, folded = _Node(current_node.state, merged, below.parent), True
        else:
            rebuilt = current_node if not folded else _Node(current_node.state, current_node.change, below)
    return rebuilt


def push(*, scope: Scope | object | None = ..., home: Home | object | None = ...,
         secrets: BoundSecrets | object | None = ..., terminal: object = ...) -> BindToken:
    """Install the current binding with the given fields changed (an omitted field is kept)."""
    given = (("scope", scope), ("home", home), ("secrets", secrets), ("terminal", terminal))
    fields: dict[str, Any] = {name: value for name, value in given if value is not ...}
    node = _fold(_STATE.get())
    state = node.state if node is not None else _EMPTY
    change = _Change(fields, state.scope)
    token = BindToken(change)
    _STATE.set(_Node(state._replace(**fields), change, node))
    return token


def _agent(scope: object) -> tuple[str, str] | None:
    from hermes.core.scope import Scope

    return (scope.tenant, scope.agent) if isinstance(scope, Scope) else None


def pop(token: BindToken) -> None:
    """Remove *token*'s change from this context's binding. Later changes replay in order, except
    those made inside a scope the replayed binding no longer has: state pushed inside a scope goes
    with it. Leaving a hosted agent is refused (`ScopeSwitchRefused`) unless *token* is the push
    that entered it."""
    node, later = _STATE.get(), []
    while node is not None and node.change is not token._change:
        later.append(node.change)
        node = node.parent
    if node is None:
        return
    before = binding()
    rebuilt = node.parent
    for change in reversed(later):
        state = rebuilt.state if rebuilt is not None else _EMPTY
        if state.scope is change.owner:
            rebuilt = _Node(state._replace(**change.fields), change, rebuilt)
    after = rebuilt.state if rebuilt is not None else _EMPTY
    if before.scope is not None and not before.scope.is_local and _agent(after.scope) != _agent(before.scope):
        base = node.parent.state if node.parent is not None else _EMPTY
        entered = _agent(token._change.fields.get("scope")) == _agent(before.scope) != _agent(base.scope)
        if not entered:
            from hermes.core.scope import ScopeSwitchRefused

            raise ScopeSwitchRefused(
                f"a reset would leave hosted agent {before.scope.agent!r} (tenant "
                f"{before.scope.tenant!r}) from inside it; only the bind that entered it can")
    _STATE.set(rebuilt)


def set_process_home(home: Home | None) -> None:
    """Pin the home this process serves as its own (an entry point calls this once, after
    `resolve()`). None returns to deriving it from the environment."""
    global _PROCESS
    _PROCESS = home


def process_home() -> Home:
    """The pinned process home, else the one `os.environ` names now. Never cached by text: a
    relative or `~` spelling, or a link retargeted since, is read as it stands at this call."""
    return _PROCESS if _PROCESS is not None else env_home(os.environ)


def process_home_pinned() -> bool:
    return _PROCESS is not None


def bound() -> Home | None:
    """The home bound in this context, or None."""
    return binding().home


def current() -> Home:
    """The home bound in this context, else the process home."""
    return binding().home or process_home()


@contextlib.contextmanager
def bind(home: Home) -> Generator[Home]:
    """Serve *home* for the duration of the block, in this context only (threads started inside
    the block do not inherit it; hand work to them through `carry()`)."""
    with push(home=home):
        yield home


def carry(fn: Callable[..., T]) -> Callable[..., T]:
    """*fn* wrapped to run in a copy of the caller's context, so a thread or executor that runs it
    serves the caller's bound home."""
    context = contextvars.copy_context()

    def run(*args: object, **kwargs: object) -> T:
        return context.copy().run(fn, *args, **kwargs)

    return run
