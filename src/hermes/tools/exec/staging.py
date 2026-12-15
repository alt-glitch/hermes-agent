"""What a sandbox on another machine gets of the profile home (`main` terminal_backends/file_sync.py).

A remote backend (ssh, modal, daytona, vercel_sandbox) sees none of this host's files. Before its first command, and
then before a command at most every 5 s, the profile's skills and its staged directories (`layout.SANDBOX_STAGING`:
attachments, pasted text, images and the caches a path the agent is handed may point into) are copied under
`<base>` there, at the relative paths docker mounts them at (`base` is `~/.hermes` on a machine with a home of its
own, `/root/.hermes` on modal, as `main`'s `iter_sync_files` callers pass). A file changed since its last copy is
copied again (its size and modification time differ); one removed here is removed there. A round that fails is
tried again whole next time: nothing is recorded until every file of it landed. Skills come without the trees
discovery skips (`.git`, `node_modules`, ...), and no symlink is followed out of the home.

`cache/generated` is never swept, so only its files of the last day go (`main`'s MEDIA_CACHE_MAX_AGE_HOURS).
"""

import io
import logging
import os
import posixpath
import shlex
import stat
import tarfile
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from hermes_plugin.terminal import BackendError

from hermes.core import layout
from hermes.tools.exec.backends.contract import Backend, Finished, Job
from hermes.tools.knowledge.skills.catalog import EXCLUDED_DIRS

logger = logging.getLogger(__name__)

INTERVAL: Final = 5.0                  # seconds between two rounds unless one is forced (`main`'s sync_interval)
GENERATED_AGE: Final = 24 * 3600.0     # how old a `cache/generated` file may be and still go
_GENERATED: Final = "cache/generated"
REMOTE: Final = frozenset({"ssh", "modal", "daytona", "vercel_sandbox"})   # backends that get a copy


@dataclass(frozen=True, slots=True)
class Entry:
    """One file of the home, and where it goes under the sandbox's base (a relative POSIX path)."""

    host: Path
    remote: str


def _files(root: Path, skip: frozenset[str] = frozenset()) -> Iterator[Path]:
    """The regular files under *root* (no symlinks), not descending into the directories named in *skip*."""
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for name in filenames:
            path = Path(directory) / name
            try:
                mode = path.lstat().st_mode
            except OSError:
                continue
            if stat.S_ISREG(mode):
                yield path


def entries(home: Path, now: float) -> list[Entry]:
    """Every file a remote sandbox gets of *home*, as of *now* (epoch seconds)."""
    found: list[Entry] = []
    skills = home / "skills"
    if skills.is_dir() and not skills.is_symlink():
        found += [Entry(path, f"skills/{path.relative_to(skills).as_posix()}")
                  for path in _files(skills, EXCLUDED_DIRS)]
    for name in layout.SANDBOX_STAGING:
        root = home / name
        if not root.is_dir() or root.is_symlink():
            continue
        for path in _files(root):
            if name == _GENERATED and path.lstat().st_mtime < now - GENERATED_AGE:
                continue
            found.append(Entry(path, f"{name}/{path.relative_to(root).as_posix()}"))
    return found


def base_for(backend: Backend) -> str:
    """Where the home's copy lives inside *backend*'s machine: under its own home, or `/root/.hermes` on modal."""
    if backend.name == "modal":
        return layout.SANDBOX_HOME
    return posixpath.join(backend.home, ".hermes") if backend.home.startswith("/") else "~/.hermes"


def _shell(path: str) -> str:
    """*path* quoted for the remote shell, a leading `~/` left for it to expand."""
    return '"$HOME"/' + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


type Signature = tuple[int, int]   # (size, mtime_ns)


class Staging:
    """The copy of one home kept in one remote sandbox."""

    def __init__(self, home: Path, backend: Backend, *, clock: Callable[[], float] = time.monotonic,
                 wall: Callable[[], float] = time.time) -> None:
        self.home, self.backend, self.base = home, backend, base_for(backend)
        self._clock, self._wall = clock, wall
        self._sent: dict[str, Signature] = {}    # remote path -> the signature of the copy that landed
        self._last: float | None = None

    def sync(self, *, force: bool = False) -> None:
        """Copy what changed since the last round (at most one round every `INTERVAL` seconds unless *force*). A
        round that fails is logged and tried again whole before a later command; the command still runs."""
        now = self._clock()
        if not force and self._last is not None and now - self._last < INTERVAL:
            return
        self._last = now
        current: dict[str, tuple[Path, Signature]] = {}
        for entry in entries(self.home, self._wall()):
            try:
                info = entry.host.stat()
            except OSError:
                continue
            current[entry.remote] = (entry.host, (info.st_size, info.st_mtime_ns))
        changed = {remote: found for remote, found in current.items() if self._sent.get(remote) != found[1]}
        gone = sorted(set(self._sent) - set(current))
        if not changed and not gone:
            return
        try:
            if changed:
                self._send(changed)
            if gone:
                self._remove(gone)
        except (BackendError, OSError) as error:
            logger.warning("staging: copying the home to the %s sandbox failed (%s); trying again before the next "
                           "command", self.backend.name, error)
            return
        for remote in gone:
            del self._sent[remote]
        self._sent.update({remote: signature for remote, (_, signature) in changed.items()})

    def _send(self, changed: dict[str, tuple[Path, Signature]]) -> None:
        archive = io.BytesIO()
        with tarfile.open(fileobj=archive, mode="w:gz") as tar:
            for remote, (host, _) in sorted(changed.items()):
                tar.add(host, arcname=remote, recursive=False)
        base = _shell(self.base)
        self._check(self.backend.run(f"mkdir -p {base} && tar -xzf - -C {base}", cwd="/", timeout=300,
                                     stop=lambda: False, stdin=archive.getvalue()), "copy")

    def _remove(self, gone: list[str]) -> None:
        targets = " ".join(_shell(posixpath.join(self.base, remote)) for remote in gone)
        self._check(self.backend.run(f"rm -f -- {targets}", cwd="/", timeout=60, stop=lambda: False), "removal")

    @staticmethod
    def _check(done: Finished, what: str) -> None:
        if done.returncode != 0:
            text = done.output.decode("utf-8", "replace").strip()[-300:]
            raise BackendError(f"the {what} ended with exit code {done.returncode}: {text}")


class Staged:
    """A remote backend whose copy of the home is brought up to date before each command it runs or starts (`main`'s
    `_before_execute`). A background job's own polls go to the backend itself."""

    def __init__(self, backend: Backend, staging: Staging) -> None:
        self.inner, self.staging = backend, staging
        self.name, self.caps, self.scratch, self.home = backend.name, backend.caps, backend.scratch, backend.home

    def run(self, script: str, *, cwd: str, timeout: float, stop: Callable[[], bool],
            stdin: bytes | None = None) -> Finished:
        self.staging.sync()
        return self.inner.run(script, cwd=cwd, timeout=timeout, stop=stop, stdin=stdin)

    def start(self, script: str, *, cwd: str, pty: bool) -> Job:
        self.staging.sync()
        return self.inner.start(script, cwd=cwd, pty=pty)

    def close(self) -> None:
        self.inner.close()


def staged(backend: Backend, home: Path) -> Backend:
    """*backend*, kept supplied with *home*'s files when it runs on another machine (`REMOTE`); the first copy is
    made now."""
    if backend.name not in REMOTE:
        return backend
    staging = Staging(home, backend)
    staging.sync(force=True)
    return Staged(backend, staging)
