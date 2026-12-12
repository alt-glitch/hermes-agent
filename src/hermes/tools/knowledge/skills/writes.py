"""Shared write locks and file revisions for user edits, installs and review forks."""

import hashlib
import os
from collections.abc import Generator, Iterable, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.fs import FileLock, read_regular_bytes

if TYPE_CHECKING:
    from hermes.tools.knowledge.skills import edits


@contextmanager
def locked(skills: edits.Skills, names: Sequence[str], *, targets_too: bool = True) -> Generator[None]:
    """Every name's lock, then every existing skill's real-path lock (profiles that share one skill
    through a symlink serialize on it), each set in one sorted order so batches never deadlock. An op
    inside a batch re-enters its name lock only: the batch already holds the target locks."""
    by_name = {skills.local / ".locks" / f"{_digest(Path(n).name)}.lock" for n in names}
    with library_lock(skills.settings.home), ExitStack() as stack:
        for path in sorted(by_name):
            path.parent.mkdir(parents=True, exist_ok=True)
            stack.enter_context(FileLock(path, timeout=None))
        paths = (found for name in names if (found := skills.find(name)) is not None)
        with target_locks(skills.root, paths if targets_too else ()):
            yield


def library_lock(home: Path) -> FileLock:
    """Serialize an entire library replacement with ordinary writes, including new names."""
    return FileLock(home / "skills.lock", timeout=None)


@contextmanager
def target_locks(root: Path, paths: Iterable[Path]) -> Generator[None]:
    """Profiles may share an actual skill directory even when their library locks differ."""
    folder = root / "skills" / ".locks" / "targets"
    targets = {folder / f"{_digest(os.path.normcase(os.path.realpath(path)))}.lock" for path in paths}
    with ExitStack() as stack:
        for path in sorted(targets):
            path.parent.mkdir(parents=True, exist_ok=True)
            stack.enter_context(FileLock(path, timeout=None))
        yield


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def revision(path: Path, data: bytes) -> str:
    return hashlib.sha256(os.fsencode(path.resolve()) + b"\0" + data).hexdigest()


def document(path: Path, *, errors: str = "strict") -> tuple[str, str]:
    """The editor text and a revision bound to the original bytes and resolved location."""
    resolved = path.resolve(strict=True)
    data = read_regular_bytes(resolved)
    if path.resolve(strict=True) != resolved:
        raise OSError("The skill source changed while reading.")
    return data.decode("utf-8-sig", errors=errors), revision(resolved, data)
