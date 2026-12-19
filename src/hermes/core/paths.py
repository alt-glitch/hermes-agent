"""Path rules every subsystem shares, each written once.

- Spelling: `~` and `$VAR` expansion over a given environment, `..` as the OS applies it.
- Containment: `is_within` / `contains`, one rule for "is P inside R" (filesystem roots, drive
  roots, UNC shares, trailing and mixed separators, case on Windows, symlinks).
- Windows: `WinPath` parses a Windows path once; WSL and MSYS forms are total functions of it.
- Meaning of `~` for a task (`TaskHome`) and of `terminal.cwd` (`parse_cwd`).

Pure where it can be: expansion and the Windows rules read only their arguments, so they are
testable on any host. `apply_pardir` and `is_within(resolve=True)` touch the filesystem because
the answer depends on where links point.
"""

import enum
import ntpath
import os
import posixpath
import re
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

_POSIX_VAR = re.compile(r"\$(\w+|\{[^}]*\}?)", re.ASCII)
_NT_VAR = re.compile(r"%([^%]+)%|\$(\w+|\{[^}]*\}?)", re.ASCII)


def shipped_resources() -> Path:
    """Find this code's own catalogs. Never search an ambient checkout or follow manifest paths."""
    package = Path(__file__).resolve().parents[1]
    site = package.parent
    if site.name != "site-packages":
        return site.parent
    # A regular wheel owns only its package files. A relocatable runtime
    # archives a copy of the tree beside venv; its manifest uses literal names.
    library = site.parent if os.name == "nt" else site.parent.parent
    if library.name.lower() != "lib" or library.parent.name != "venv":
        return package
    from hermes.core.fs import read_json

    root = library.parent.parent
    try:
        data = read_json(root / "manifest.json", follow_symlinks=False)
    except OSError:
        return package
    repo = root / "repo"
    if (isinstance(data, dict) and type(data.get("schema")) is int and data["schema"] == 1
            and data.get("repo") == "repo" and data.get("venv") == "venv" and data.get("store") == "store"
            and repo.is_dir() and not repo.is_symlink() and not repo.is_junction()):
        return repo
    return package


def expand_vars(text: str, environ: Mapping[str, str], *, nt: bool = os.name == "nt") -> str:
    """`$NAME` and `${NAME}` (and `%NAME%` on Windows) from *environ*; unknown names stay as written.

    Windows variable names are case-insensitive, so lookups there fold case."""
    if "$" not in text and not (nt and "%" in text):
        return text
    names = {key.upper(): value for key, value in environ.items()} if nt else environ

    def lookup(name: str, whole: str) -> str:
        return names.get(name.upper() if nt else name, whole)

    def repl(match: re.Match[str]) -> str:
        whole = match[0]
        if nt and match[1] is not None:
            return lookup(match[1], whole)
        name = match[2] if nt else match[1]
        if name.startswith("{"):
            if not name.endswith("}"):
                return whole
            name = name[1:-1]
        return lookup(name, whole)

    return (_NT_VAR if nt else _POSIX_VAR).sub(repl, text)


def user_home(environ: Mapping[str, str], *, nt: bool = os.name == "nt") -> str | None:
    """The account home *environ* names: `HOME` (POSIX, else the password database), or
    `USERPROFILE` then `HOMEDRIVE`+`HOMEPATH` (Windows). None when nothing names one."""
    if nt:
        names = {key.upper(): value for key, value in environ.items()}
        if names.get("USERPROFILE"):
            return names["USERPROFILE"]
        drive, path = names.get("HOMEDRIVE", ""), names.get("HOMEPATH", "")
        return drive + path if path else None
    if "HOME" in environ:
        return environ["HOME"]
    try:
        import pwd

        return pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError, OSError):
        return None


def expand_user(text: str, environ: Mapping[str, str], *, nt: bool = os.name == "nt") -> str:
    """A leading `~` or `~user` expanded the way `os.path.expanduser` does, from *environ*.
    Both separators end the `~` word on Windows; only `/` on POSIX."""
    if not text.startswith("~"):
        return text
    seps = "\\/" if nt else "/"
    end = next((i for i, ch in enumerate(text) if i and ch in seps), len(text))
    if end == 1:
        home = user_home(environ, nt=nt)
    elif nt:
        own = user_home(environ, nt=True)
        home = None if own is None else os.path.join(os.path.dirname(own), text[1:end])
    else:
        try:
            import pwd

            home = pwd.getpwnam(text[1:end]).pw_dir
        except (ImportError, KeyError):
            home = None
    if home is None:
        return text
    home = home.rstrip(seps)
    return (home + text[end:]) or seps[-1]


def anchored(raw: str, base: Path, environ: Mapping[str, str]) -> Path:
    """Where *raw* points: `~` from *environ*, a relative path joined to *base*, then through symlinks."""
    path = Path(expand_user(raw, environ))
    return (path if path.is_absolute() else base / path).resolve()


def apply_pardir(spelled: str, cwd: str | None = None) -> str:
    """*spelled* made absolute with its `.`, `..` and repeated separators applied as POSIX applies
    them: a `..` after a symlink climbs the link's target (that prefix comes back real), any other
    `..` drops the component before it, so a symlinked root keeps its spelling. Windows collapses
    `..` lexically before the filesystem sees it, as `normpath` does.

    A missing component before a `..` is read as if it existed (the OS would fail there)."""
    if "\0" in spelled:
        raise ValueError("embedded null byte")
    if os.name == "nt":
        return os.path.normpath(os.path.join(cwd or os.getcwd(), spelled))
    absolute = spelled if spelled.startswith("/") else os.path.join(cwd or os.getcwd(), spelled)
    parts = absolute.split("/")
    if ".." not in parts:  # nothing the filesystem must decide: `.` and `//` are lexical
        return "/" + "/".join(part for part in parts if part and part != ".")
    path = "/"
    for part in parts:
        if part == "..":
            path = os.path.dirname(os.path.realpath(path) if os.path.islink(path) else path)
        elif part and part != ".":
            path = os.path.join(path, part)
    return path


# --- containment ---------------------------------------------------------------------------


def contains(root: str, path: str, *, flavor: ModuleType = os.path) -> bool:
    """Lexical containment of absolute *path* in absolute *root* under *flavor* (`posixpath` or
    `ntpath`): equal, or below it. Separators, `.`/`..`, a trailing separator and (Windows) case
    are normalized; a filesystem root contains everything on it; another drive, a relative
    input or a NUL never is."""
    if "\0" in root or "\0" in path:
        return False
    root_n = flavor.normcase(flavor.normpath(root))
    path_n = flavor.normcase(flavor.normpath(path))
    if not (flavor.isabs(root_n) and flavor.isabs(path_n)):
        return False
    try:
        return flavor.commonpath([root_n, path_n]) == root_n
    except ValueError:  # different drives or UNC shares
        return False


def is_within(path: str | os.PathLike[str], root: str | os.PathLike[str], *, resolve: bool = True) -> bool:
    """*path* is *root* or lies below it. *resolve* (the default) compares the directories the OS
    opens (symlinks followed, relative inputs taken from the cwd); `resolve=False` compares the
    spellings, made absolute."""
    path_s, root_s = os.fspath(path), os.fspath(root)
    if "\0" in path_s or "\0" in root_s:
        return False
    if resolve:
        path_s, root_s = os.path.realpath(path_s), os.path.realpath(root_s)
    else:
        path_s, root_s = os.path.abspath(path_s), os.path.abspath(root_s)
    return contains(root_s, path_s)


# --- Windows paths -------------------------------------------------------------------------


class WinKind(enum.Enum):
    DRIVE = "drive"            # C:\x (also \\?\C:\x)
    DRIVE_RELATIVE = "drive_relative"  # C:x, C: (relative to that drive's cwd: no fixed meaning)
    UNC = "unc"                # \\server\share\x (also \\?\UNC\server\share\x)
    WSL = "wsl"                # \\wsl$\Distro\x, \\wsl.localhost\Distro\x
    ROOTED = "rooted"          # \x (relative to the current drive: no fixed meaning)
    DEVICE = "device"          # \\.\pipe\x, \\?\Volume{...}\ (no file-system path elsewhere)
    RELATIVE = "relative"


_DRIVE = re.compile(r"([A-Za-z]):(.*)", re.DOTALL)


class WinPath(NamedTuple):
    """A Windows path parsed once. `parts` are the components after the anchor, with `.` and `..`
    applied the way Windows applies them (lexically)."""

    kind: WinKind
    drive: str = ""        # upper-case letter for DRIVE/DRIVE_RELATIVE
    host: str = ""         # UNC server, or the WSL distro
    share: str = ""        # UNC share
    parts: tuple[str, ...] = ()

    @classmethod
    def parse(cls, raw: str) -> WinPath:
        text = raw.strip().replace("/", "\\")
        if text.startswith(("\\\\?\\", "\\\\.\\")):
            rest = text[4:]
            if rest[:4].upper() == "UNC\\":
                return cls._unc(rest[4:])
            match = _DRIVE.fullmatch(rest)
            if match and text[2] == "?" and match[2].startswith("\\"):
                return cls(WinKind.DRIVE, match[1].upper(), parts=_components(match[2]))
            return cls(WinKind.DEVICE, parts=_components(rest))
        if text.startswith("\\\\"):
            return cls._unc(text[2:])
        match = _DRIVE.fullmatch(text)
        if match:
            kind = WinKind.DRIVE if match[2].startswith("\\") else WinKind.DRIVE_RELATIVE
            return cls(kind, match[1].upper(), parts=_components(match[2]))
        if text.startswith("\\"):
            return cls(WinKind.ROOTED, parts=_components(text))
        return cls(WinKind.RELATIVE, parts=_components(text, anchored=False))

    @classmethod
    def _unc(cls, rest: str) -> WinPath:
        host, _, tail = rest.partition("\\")
        share, _, tail = tail.partition("\\")
        if host.lower() in ("wsl$", "wsl.localhost") and share:
            return cls(WinKind.WSL, host=share, parts=_components(tail))
        if not host or not share:
            return cls(WinKind.DEVICE, parts=_components(rest))
        return cls(WinKind.UNC, host=host, share=share, parts=_components(tail))

    def to_windows(self) -> str | None:
        """The normalized Windows spelling, None for kinds with no fixed meaning."""
        tail = "\\".join(self.parts)
        if self.kind is WinKind.DRIVE:
            return f"{self.drive}:\\{tail}"
        if self.kind is WinKind.UNC:
            return f"\\\\{self.host}\\{self.share}" + (f"\\{tail}" if tail else "")
        if self.kind is WinKind.WSL:
            return f"\\\\wsl.localhost\\{self.host}" + (f"\\{tail}" if tail else "\\")
        return None

    def to_wsl(self) -> str | None:
        """The path inside WSL: a drive under `/mnt/<letter>`, a distro path from its root; None
        for kinds WSL cannot name."""
        tail = "/".join(self.parts)
        if self.kind is WinKind.DRIVE:
            return f"/mnt/{self.drive.lower()}/{tail}"
        if self.kind is WinKind.WSL:
            return f"/{tail}"
        return None

    def to_msys(self) -> str | None:
        """The path Git Bash / MSYS uses: `/c/x` for a drive, `//server/share/x` for a share."""
        tail = "/".join(self.parts)
        if self.kind is WinKind.DRIVE:
            return f"/{self.drive.lower()}/{tail}"
        if self.kind is WinKind.UNC:
            return f"//{self.host}/{self.share}" + (f"/{tail}" if tail else "")
        return None


def _components(text: str, *, anchored: bool = True) -> tuple[str, ...]:
    """Windows applies `.` and `..` lexically before the filesystem sees a path; a `..` never
    climbs above the anchor, and a relative path keeps the leading ones it cannot apply."""
    parts: list[str] = []
    for part in text.split("\\"):
        if not part or part == ".":
            continue
        if part == ".." and parts and parts[-1] != "..":
            parts.pop()
        elif part != ".." or not anchored:
            parts.append(part)
    return tuple(parts)


_MOUNT = re.compile(r"/mnt/([a-z])(?:/(.*))?", re.DOTALL)
_MSYS = re.compile(r"/([a-zA-Z])(?:/(.*))?", re.DOTALL)


def from_wsl(posix: str) -> WinPath | None:
    """The Windows drive path a WSL `/mnt/<letter>/...` path names, else None."""
    match = _MOUNT.fullmatch(posix)
    return None if match is None else WinPath(WinKind.DRIVE, match[1].upper(), parts=_components((match[2] or "").replace("/", "\\")))


def from_msys(posix: str) -> WinPath | None:
    """The Windows drive path an MSYS `/c/...` path names, else None."""
    match = _MSYS.fullmatch(posix)
    return None if match is None else WinPath(WinKind.DRIVE, match[1].upper(), parts=_components((match[2] or "").replace("/", "\\")))


# --- what `~` and terminal.cwd mean for a task ----------------------------------------------


class TaskHome(NamedTuple):
    """The directory `~` names for one task: the sandbox home when hosted, the profile home in
    profile mode, else the account home. Decided once when the task binds."""

    path: str

    def expand(self, text: str, *, nt: bool = os.name == "nt") -> str:
        """`~`, `~/x` and (Windows) `~\\x` under this home; `~user` from the password database;
        anything else unchanged. Never runs a shell."""
        if text == "~" or text.startswith("~/") or (nt and text.startswith("~\\")):
            flavor = ntpath if nt else posixpath
            return flavor.join(self.path, text[2:]) if len(text) > 2 else self.path
        if text.startswith("~"):
            return expand_user(text, {"HOME": self.path, "USERPROFILE": self.path}, nt=nt)
        return text


CWD_PLACEHOLDERS = frozenset({"", ".", "./", "auto", "cwd"})


class Placeholder(enum.Enum):
    """`terminal.cwd` asks for the launch directory."""

    LAUNCH = "launch"


class Absolute(NamedTuple):
    path: str


Cwd = Placeholder | Absolute


def parse_cwd(value: object, home: TaskHome, *, nt: bool = os.name == "nt") -> Cwd:
    """`terminal.cwd` parsed once: a placeholder (`""`, `.`, `./`, `auto`, `cwd`, any case and
    spacing, or unset) or an absolute directory (`~` expanded under *home*). A relative path
    raises `ValueError`: it would mean a different directory in every process."""
    if value is None:
        return Placeholder.LAUNCH
    if not isinstance(value, str):
        raise ValueError(f"terminal.cwd must be a string, got {type(value).__name__}")
    text = value.strip()
    if text.lower() in CWD_PLACEHOLDERS:
        return Placeholder.LAUNCH
    flavor = ntpath if nt else posixpath
    expanded = home.expand(text, nt=nt)
    if not flavor.isabs(expanded):
        raise ValueError(f"terminal.cwd must be absolute or a placeholder, got {value!r}")
    return Absolute(flavor.normpath(expanded))


def effective_cwd(cwd: Cwd, launch: str) -> str:
    """The directory a command runs in: *launch* for a placeholder or a directory that no longer
    exists, else the configured one."""
    if isinstance(cwd, Absolute) and os.path.isdir(cwd.path):
        return cwd.path
    return launch
