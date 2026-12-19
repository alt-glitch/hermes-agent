"""Standard-library peer for a terminal with its own filesystem.

Runs *there* via python3 -I -S. Requests and replies are JSON over pipes. The read-only page
module accompanies this file so a remote read can count lines without shipping the whole file.
The caller does validation and text edits, this peer checks file identity again on publication.
"""

import base64
import errno
import hashlib
import json
import os
import stat
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict

if TYPE_CHECKING:
    from hermes.tools.files.completion import directory_items
    from hermes.tools.files.instruction_match import Instruction, instruction
    from hermes.tools.files.page import read_page

Request = dict[str, Any]


class GuardSettings(TypedDict, total=False):
    """The path policy the controller sends with every request (`remote.Peer._guard`)."""

    env: Sequence[str]                      # project env file names, any folder
    files: Sequence[str]                    # credential files in a Hermes home
    dirs: Sequence[str]                     # folders of a Hermes home never read
    instructions: Sequence[str] | None     # instruction-file patterns a write must have approved (None: no review)
    user_files: Sequence[str]               # credential files in the user's home, never written
    user_dirs: Sequence[str]
    system: Sequence[str]                   # path prefixes never written
    sockets: Sequence[str]
    roots: Sequence[str]                    # HERMES_WRITE_SAFE_ROOT
    approved: list[Instruction]         # the reviewed instruction writes an apply carries


class Expected(TypedDict, total=False):
    """What the caller saw of an entry it is about to replace: one of these."""

    absent: bool
    link: str
    oversized: list[int]                # dev, ino, size, mtime_ns
    sha: str


class SearchQuery(TypedDict):
    """A search's own arguments, for a fallback that is not ripgrep."""

    target: str
    pattern: str
    mode: str
    context: int
    file_glob: str | None
    glob: str | None
    multiline: bool


class PeerParams(TypedDict, total=False):
    """An action's own arguments; which keys it reads is in its function."""

    offset: int | None
    limit: int
    tail: int | None
    budget: int
    length: int
    binary: list[str]
    entry: bool
    resolved: str
    expected: Expected
    data: str
    destination: str
    resolved_destination: str
    approved: list[Instruction]
    prefix: str
    kind: str | None
    words: list[str]
    fetch: int
    listing: bool
    query: SearchQuery


class PeerRequest(PeerParams, total=False):
    """One request to the file peer."""

    action: str
    cwd: str
    path: str
    guard: GuardSettings


class PeerReply(TypedDict, total=False):
    """The peer's answer: the resolved path and what the action found (or an error)."""

    path: str
    error: str
    page: dict[str, Any]
    offset: int
    version: list[int] | None
    sha: str
    data: str
    link: str
    absent: bool
    oversized: list[int]
    review: list[Instruction]
    success: bool
    items: list[str]
    lines: list[str]
    omitted: int
    cut: bool                           # a search's output reached the bound: there may be more rows


def expand(raw: str, home: Path) -> Path:
    """`~` and `~/...` against *home*, the home where the files are (never this process's own when it is not there)."""
    return home if raw == "~" else home / raw[2:] if raw.startswith("~/") else Path(raw)


class Guard:
    """Which paths the file tools may read and write where the files are. The decision is made on resolved paths:
    *resolve* resolves one there, *cwd* is where relative paths start, *homes* the Hermes homes there."""

    def __init__(self, settings: GuardSettings, home: Path, homes: tuple[Path, ...], cwd: Path,
                 resolve: Callable[[Path], Path],
                 judge: Callable[[Path, Path, tuple[Path, ...], tuple[str, ...]], Instruction | None],
                 expand: Callable[[str], Path]) -> None:
        self.control, self.cwd, self.resolve, self.judge, self.expand = settings, cwd, resolve, judge, expand
        self.home, self.homes = home, homes
        self.safe = tuple(resolve(expand(p)) for p in settings["roots"])
        self.blocked = {resolve(base / name) for base in homes for name in settings["files"]}
        self.blocked_dirs = {resolve(base / name) for base in homes for name in settings["dirs"]}
        self.protected = {resolve(home / name) for name in settings["user_files"]}
        self.protected.update(resolve(base / "config.yaml") for base in homes)
        self.protected_dirs = {resolve(home / name) for name in settings["user_dirs"]}
        self.review: list[Instruction] = []

    @classmethod
    def here(cls, settings: GuardSettings, profile: Path,
             judge: Callable[[Path, Path, tuple[Path, ...], tuple[str, ...]], Instruction | None]) -> Guard:
        """The guard of the computer this runs on (the Python peer, running where the files are)."""
        home = Path.home()
        root = profile.resolve()
        if root.parent.name == "profiles":
            root = root.parent.parent
        homes = {root, (home / ".hermes").resolve()}
        for base in tuple(homes):
            if (base / "profiles").is_dir():
                homes.update(p.resolve() for p in (base / "profiles").iterdir() if p.is_dir())
        return cls(settings, home, tuple(homes), Path.cwd(), Path.resolve, judge, lambda raw: Path(raw).expanduser())

    def check(self, path: Path, write: bool) -> None:
        if (path.name.casefold() in self.control["env"] or path in self.blocked
                or any(root == path or root in path.parents for root in self.blocked_dirs)
                or str(path).split("/")[1] in ("proc", "dev", "sys")):
            raise PermissionError(f"Access denied to protected file: {path}")
        if write:
            if self.safe and not any(root in path.parents for root in self.safe):
                raise PermissionError(f"Write outside HERMES_WRITE_SAFE_ROOT: {path}")
            if (path in self.protected
                    or any(root == path or root in path.parents for root in self.protected_dirs)
                    or str(path).startswith(tuple(self.control["system"])) or str(path) in self.control["sockets"]):
                raise PermissionError(f"Write denied to protected file: {path}")

    def path(self, raw: str, *, write: bool, entry: bool = False) -> Path:
        path = self.cwd / self.expand(raw)
        named = self.resolve(path.parent) / path.name
        resolved = self.resolve(path)
        self.check(resolved, write)
        if named != resolved:
            self.check(named, write)
        patterns = self.control["instructions"]
        if write and patterns is not None:
            hit = self.judge(path, resolved, self.homes, tuple(patterns))
            if hit:
                self.review.append(hit)
                approved = self.control.get("approved")
                if approved is not None and list(hit) not in approved:
                    raise PermissionError("The protected path changed since approval.")
        return named if entry else resolved


def _version(path: Path) -> list[int]:
    info = path.lstat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _regular(path: Path) -> None:
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"Expected a regular file: {path}")


def _digest(path: Path) -> str:
    result = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"Expected a regular file: {path}")
        for part in iter(lambda: file.read(1024 * 1024), b""):
            result.update(part)
    return result.hexdigest()


def _read(path: Path, request: Request) -> Request:
    if path.is_dir():
        entries = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name))
        rows = [f"{path}: {len(entries)} entries"]
        rows.extend(p.name + ("/" if p.is_dir() else "") for p in entries[:500])
        return {"page": {"path": str(path), "is_directory": True, "total_entries": len(entries),
                         "content": "\n".join(rows)[:request["budget"]], "truncated": len(entries) > 500}}
    offset, limit, length = request["offset"], request["limit"], request["length"]
    if not path.exists():
        return {"page": read_page(str(path), offset, limit, length)}
    _regular(path)
    if path.suffix.lower() in request["binary"]:
        raise ValueError(f"Cannot read binary file '{path}' ({path.suffix.lower()}).")
    version = _version(path)
    if request["tail"]:
        count = read_page(str(path), 1, 1, length)["total_lines"]
        offset = max(1, count - request["tail"] + 1)
    page = read_page(str(path), offset, limit, length)
    if page.get("error"):
        return {"page": page}
    digest = _digest(path)
    if _version(path) != version:
        raise ValueError("File changed during read. Read it again.")
    return {"page": page, "offset": offset, "version": version, "sha": digest}


def _snapshot(path: Path, limit: int, *, preview: bool = False,
              offset: int | None = None, length: int = 0) -> Request:
    if path.is_symlink():
        return {"link": os.readlink(path)}
    try:
        _regular(path)
    except FileNotFoundError:
        return {"absent": True}
    version = _version(path)
    if version[2] > limit:
        return {"oversized": version[:4]}
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular file.")
        if preview and (info.st_nlink != 1 or version[:2] != [info.st_dev, info.st_ino]):
            raise PermissionError
        if offset is None:
            data = file.read(limit + 1)
        else:
            if not preview or not 0 <= offset <= info.st_size or not 0 < length <= 1024 * 1024:
                raise ValueError("Invalid file range.")
            file.seek(offset)
            data = file.read(length)
    if len(data) > limit or _version(path) != version:
        raise ValueError("File changed during read. Read it again.")
    if not preview and b"\x00" in data[:8192]:
        raise ValueError(f"Cannot patch binary file: {path}")
    result = {"data": base64.b64encode(data).decode("ascii")}
    if offset is not None:
        return {**result, "version": version}
    return result


def _matches(path: Path, expected: Request) -> bool:
    if expected.get("absent"):
        return not os.path.lexists(path)
    if "link" in expected:
        return path.is_symlink() and os.readlink(path) == expected["link"]
    _regular(path)
    if "oversized" in expected:
        return _version(path)[:4] == expected["oversized"]
    return _digest(path) == expected["sha"]


def _publish(path: Path, data: bytes, expected: Request) -> None:
    """The peer runs without Hermes installed. Keep the staging file in the approved directory."""
    if path.parent.resolve() != path.parent:
        raise ValueError("Folder changed since patch validation.")
    path.parent.mkdir(parents=True, exist_ok=True)
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        old = None if expected.get("absent") else os.stat(path.name, dir_fd=parent, follow_symlinks=False)
        if old is not None and not stat.S_ISREG(old.st_mode):
            raise ValueError("Expected a regular file.")
        temp = f".hermes-{os.urandom(12).hex()}.tmp"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        with os.fdopen(fd, "wb") as stage:
            original = os.fstat(fd)

            def own_stage() -> bool:
                return os.path.samestat(original, os.stat(temp, dir_fd=parent, follow_symlinks=False))

            try:
                stage.write(data)
                stage.flush()
                if old is not None:
                    os.fchmod(fd, stat.S_IMODE(old.st_mode))
                os.fsync(fd)
                if (not os.path.samestat(path.parent.lstat(), os.fstat(parent))
                        or path.parent.resolve() != path.parent or not _matches(path, expected)
                        or (old is not None and not os.path.samestat(old, path.lstat())) or not own_stage()):
                    raise ValueError("File changed while writing. Read it again.")
                if old is None:
                    os.link(temp, path.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                else:
                    os.replace(temp, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            finally:
                with suppress(FileNotFoundError):
                    if own_stage():
                        os.unlink(temp, dir_fd=parent)
        try:
            os.fsync(parent)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    finally:
        os.close(parent)


def _apply(path: Path, request: Request, guard: Guard) -> Request:
    expected = request["expected"]
    if str(path) != request["resolved"] or not _matches(path, expected):
        raise ValueError("File changed since patch validation.")
    if "data" in request:
        data = base64.b64decode(request["data"], validate=True)
        _publish(path, data, expected)
        if _digest(path) != hashlib.sha256(data).hexdigest():
            raise ValueError("Post-write verification failed. Read the file again.")
    elif "destination" in request:
        dest = guard.path(request["destination"], write=True, entry=True)
        if str(dest) != request["resolved_destination"]:
            raise ValueError("Move destination changed since patch validation.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.link(path, dest, follow_symlinks=False)
        try:
            path.unlink()
        except OSError:
            if os.path.samestat(path.lstat(), dest.lstat()):
                dest.unlink()
            raise
    else:
        path.unlink()
    return {"success": True, "version": _version(dest) if "destination" in request else
            _version(path) if "data" in request else None}


def respond(request: Request, profile: Path) -> Request:
    os.chdir(request["cwd"])
    action = request["action"]
    settings = request["guard"]
    if action == "apply":
        settings["approved"] = request.get("approved") or []
    guard = Guard.here(settings, profile, instruction)
    path = guard.path(request["path"], write=action in ("snapshot", "apply"), entry=request.get("entry", False))
    if action == "read":
        result = _read(path, request)
    elif action == "snapshot":
        result = _snapshot(path, request["limit"])
        result["review"] = guard.review
    elif action == "apply":
        result = _apply(path, request, guard)
    elif action == "preview":
        root = Path.cwd()
        named = root / Path(request["path"]).expanduser()
        if (not root.name or path != named or root not in path.parents
                or any(home == path or home in path.parents for home in guard.homes)):
            raise PermissionError
        result = _snapshot(path, request["limit"], preview=True, offset=request.get("offset"),
                           length=request.get("length", 0))
    elif action == "complete":
        items = directory_items(path, request["prefix"], request["kind"], request["limit"],
                                exclude=profile / "profiles")
        result = {"items": items}
    else:
        raise ValueError("Unknown file operation.")
    return {"path": str(path), **result}


if __name__ == "__main__":
    try:
        print(json.dumps(respond(json.loads(sys.stdin.buffer.read()), Path(sys.argv[1]))))
    except (OSError, ValueError, RuntimeError) as problem:
        print(json.dumps({"error": str(problem)}))
