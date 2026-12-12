"""Discovery and quarantine of skills in an explicitly trusted conversation workspace."""

import logging
from collections.abc import Collection, Mapping
from pathlib import Path

from hermes.core import paths

logger = logging.getLogger(__name__)


def root(cwd: Path, environ: Mapping[str, str]) -> Path | None:
    """A repository marker can be a worktree file. A dotfiles checkout at home does not count."""
    try:
        start = cwd.resolve()
        found = next((p for p in (start, *start.parents) if (p / ".git").exists()), None)
        user = paths.user_home(environ)
        return None if user and found == Path(user).resolve() else found
    except (OSError, RuntimeError):
        return None


def matches(directory: Path, entry: str, environ: Mapping[str, str]) -> bool:
    # A relative grant like "." must not match every project opened in a separate process.
    try:
        granted = Path(paths.expand_user(paths.expand_vars(entry, environ), environ))
        return granted.is_absolute() and granted.resolve() == directory
    except (OSError, RuntimeError, ValueError):
        return False


def roots(cwd: Path | None, trusted: Collection[str], local: Path, environ: Mapping[str, str]) -> tuple[Path, ...]:
    if cwd is None or not trusted:
        return ()
    directory = root(cwd, environ)
    if not directory or not any(matches(directory, entry, environ) for entry in trusted):
        return ()
    candidates = []
    for sub in (".hermes", ".agents"):
        path = directory / sub / "skills"
        try:
            if path.is_dir() and path.resolve() == path and path != local.resolve():
                candidates.append(path)
        except (OSError, RuntimeError):
            continue
    return tuple(candidates)


def eligible(path: Path) -> bool:
    """A pull can replace any file under a trusted directory. Inspect the current tree each
    time, before consulting even a cached manifest. Do not touch redirected files or pipes."""
    from hermes.tools.knowledge.skills import guard

    try:
        folder = path.parent
        if path.resolve() != path or not path.is_file():
            return False
        for member in folder.rglob("*"):
            if (member.is_symlink() or member.is_junction()
                    or not (member.is_dir() or member.is_file())):
                return False
        verdict, _ = guard.scan(folder, strict=True)
        if verdict != "dangerous":
            return True
        logger.warning("Project skill quarantined by security scan: %s", folder)
    except Exception:
        logger.warning("Could not scan project skill: %s", path, exc_info=True)
    return False
