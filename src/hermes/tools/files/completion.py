"""Reference completion on the machine that owns a workspace.

Like page.py, this runs in the terminal's standard-library-only worker too. Directory completion
does one listing. Only unqualified names use the bounded local workspace index.
"""

import heapq
import os
import re
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path


def _visible_entries(directory: Path, exclude: Path | None) -> Iterator[tuple[str, bool]]:
    with os.scandir(directory) as entries:
        for entry in entries:
            if not entry.name.isprintable() or (exclude and Path(entry.path) == exclude):
                continue
            try:
                if entry.is_symlink() or (os.name == "nt" and Path(entry.path).is_junction()):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    yield entry.name, True
                elif entry.is_file(follow_symlinks=False):
                    yield entry.name, False
            except OSError:
                continue


def _matches_kind(kind: str | None, directory: bool) -> bool:
    return kind in (None, "any") or kind == ("folder" if directory else "file")


def directory_items(root: Path, prefix: str, kind: str | None, limit: int,
                    *, exclude: Path | None = None) -> tuple[str, ...]:
    """An @reference stays in the chosen workspace. Shell path completion may name other directories."""
    planned = completion_plan(root, prefix, kind, exclude, lambda raw: Path(raw).expanduser())
    if planned is None:
        return ()
    directory, shown, partial = planned
    if kind and directory.resolve(strict=True) != directory:
        return ()
    return pick(_visible_entries(directory, exclude), shown, partial, kind, limit)


def completion_plan(root: Path, prefix: str, kind: str | None, exclude: Path | None,
                    expand: Callable[[str], Path]) -> tuple[Path, str, str] | None:
    """The directory *prefix* lists under *root* (`~` *expand*ed where the files are), what is shown before each name
    and the partial name typed; None for a prefix that leaves the workspace. A reference (*kind* given) must also
    name the directory as it is: the caller checks that it resolves to itself."""
    shown, slash, partial = prefix.replace(os.sep, "/").rpartition("/")
    shown += slash
    if shown.startswith(("//", "/??/")) or "\0" in prefix:
        return None
    if kind and re.fullmatch(r"/[^/]*", prefix):
        shown = ""  # @/Desktop is the shorthand for @Desktop
    directory = root / expand(shown)
    if kind:
        if ".." in directory.parts or not directory.is_relative_to(root):
            return None
        if exclude and directory.is_relative_to(exclude):
            return None
    return directory, shown, partial


def pick(entries: Iterable[tuple[str, bool]], shown: str, partial: str, kind: str | None,
         limit: int) -> tuple[str, ...]:
    """The first *limit* of a directory's *entries* (name, is a folder) that complete *partial*."""
    fold = partial == partial.lower()
    candidates = (shown + name + ("/" if is_dir else "") for name, is_dir in entries
                  if _matches_kind(kind, is_dir) and (partial.startswith(".") or not name.startswith("."))
                  and (name.lower() if fold else name).startswith(partial))
    return tuple(heapq.nsmallest(limit, candidates, key=str.lower))


def workspace_names(root: Path, exclude: Path | None, skip: tuple[str, ...]) -> Iterator[str]:
    """Visit siblings before descendants, so one large subtree cannot displace the top level."""
    pending = deque([root])
    while pending:
        directory = pending.popleft()
        try:
            if directory.resolve(strict=True) != directory:
                continue
            for name, folder in _visible_entries(directory, exclude):
                if folder and name in skip:
                    continue
                path = directory / name
                yield path.relative_to(root).as_posix() + ("/" if folder else "")
                if folder and not name.startswith("."):
                    pending.append(path)
        except (OSError, RuntimeError):
            continue


def _score(name: str, query: str) -> int | None:
    lowered = name.lower()
    if lowered == query:
        return 0
    if lowered.startswith(query):
        return 1
    if query in lowered:
        parts = re.split(r"[-_.]|(?<=[^A-Z])(?=[A-Z])", name)
        return 2 if any(part.lower().startswith(query) for part in parts) else 3
    letters = iter(lowered)
    return 4 if all(char in letters for char in query) else None


def ranked_items(names: tuple[str, ...], prefix: str, kind: str, limit: int) -> tuple[str, ...]:
    query = prefix.lower()
    ranked = []
    for path in names:
        directory = path.endswith("/")
        name = path.removesuffix("/").rpartition("/")[2]
        if not _matches_kind(kind, directory) or (name.startswith(".") and not query.startswith(".")):
            continue
        score = _score(name, query)
        if score is not None:
            ranked.append((score, len(name), not directory, len(path), path))
    return tuple(row[-1] for row in heapq.nsmallest(limit, ranked))
