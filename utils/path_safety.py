"""Shared path validation helpers for tool implementations (skills, cron, credential files, file tools)."""

import os
import re
from pathlib import Path
from typing import Optional


def is_within(path: str | os.PathLike, root: str | os.PathLike, *, resolve: bool = True) -> bool:
    """Whether *path* is *root* or lies below it.

    Both sides are made absolute and normalized (real paths, symlinks and ``..`` followed, unless
    ``resolve=False`` keeps them lexical for paths that name another machine), then compared by
    whole components, so ``/`` contains everything and ``/a/b2`` is not inside ``/a/b``.
    A path that cannot be normalized (embedded NUL, another drive) is never inside.
    """
    normalize = os.path.realpath if resolve else os.path.abspath
    try:
        target = os.path.normcase(normalize(os.fspath(path)))
        base = os.path.normcase(normalize(os.fspath(root)))
        return os.path.commonpath([target, base]) == base
    except (OSError, ValueError):
        return False


def validate_within_dir(path: Path, root: Path) -> Optional[str]:
    """Error message if *path* does not resolve inside *root* (symlinks and ``..`` followed)."""
    if is_within(path, root):
        return None
    try:
        shown = f"'{path.resolve()}' is not in the subpath of '{root.resolve()}'"
    except (OSError, ValueError) as exc:
        shown = str(exc)
    return f"Path escapes allowed directory: {shown}"


def respell_home_prefix(path: str, *, windows: bool) -> str:
    """*path* with a Windows home prefix ``~\\`` spelled ``~/``. On a Windows path both separators
    end the ``~`` token, so ``~\\notes.txt`` and ``~/notes.txt`` name one file and must reach the
    one expansion as one spelling; elsewhere ``~\\notes.txt`` is a literal name and is kept."""
    return "~/" + path[2:] if windows and path.startswith("~\\") else path


def has_traversal_component(path_str: str) -> bool:
    """Cheap pre-check for a literal ``..`` component before full resolution."""
    return ".." in Path(path_str).parts


# Control chars + Unicode line separators (NEL, LS, PS): newline-bearing paths are legal POSIX
# names, but they corrupt line-delimited protocols (MEDIA: tags) and forge log lines. Same
# class as _LOG_UNSAFE_CHARS in agent.redact.
_UNSAFE_PATH_CHARS = re.compile(r"[\x00-\x1f\x7f\x85  ]")


def has_unsafe_path_chars(path_str: str) -> bool:
    """True when *path_str* contains control characters or line separators."""
    return bool(_UNSAFE_PATH_CHARS.search(path_str))
