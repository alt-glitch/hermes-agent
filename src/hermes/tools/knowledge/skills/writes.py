"""Shared write locks and file revisions for user edits, installs and review forks."""

import hashlib
import os
from collections.abc import Generator, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.fs import FileLock

if TYPE_CHECKING:
    from hermes.tools.knowledge.skills import edits


@contextmanager
def locked(skills: edits.Skills, names: Sequence[str], *, targets_too: bool = True) -> Generator[None]:
    """Every name's lock, then every existing skill's real-path lock (profiles that share one skill
    through a symlink serialize on it), each set in one sorted order so batches never deadlock. An op
    inside a batch re-enters its name lock only: the batch already holds the target locks."""
    by_name = {skills.local / ".locks" / f"{_digest(Path(n).name)}.lock" for n in names}
    with ExitStack() as stack:
        for path in sorted(by_name):
            path.parent.mkdir(parents=True, exist_ok=True)
            stack.enter_context(FileLock(path, timeout=None))
        targets = set()
        for name in names if targets_too else ():
            if (found := skills.find(name)) is not None:
                real = os.path.normcase(os.path.realpath(found))
                targets.add(skills.root / "skills" / ".locks" / "targets" / f"{_digest(real)}.lock")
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
    data = path.read_bytes()
    return data.decode("utf-8-sig", errors=errors), revision(path, data)
