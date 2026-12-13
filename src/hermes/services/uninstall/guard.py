"""Whether a directory is a Hermes home the uninstaller may empty (`main`'s `hermes_cli/data_cleanup.py`).

Every mode vets the home before its first step: a home that is a filesystem root, holds the account's
home folder, lies inside the code being removed, is a file, or carries no marker with Hermes's own
content is refused, and nothing is removed. A wipe of the whole tree also refuses a home that is a
link (its target is a directory the person placed elsewhere). `HERMES_HOME` pointed at a project by
mistake must never cost that project.
"""

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Final

from hermes.core.config.schema import defaults
from hermes.core.config.yaml import YamlError, parse

#: Left by `--data` in the (vetted) home it emptied: its markers are gone, and the code uninstall that
#: follows must still recognise the directory Hermes itself cleaned.
DATA_REMOVED_RECORD: Final = ".hermes-data-removed"
_STATE_TABLES: Final = frozenset({"schema_version", "sessions", "messages"})


class Refused(Exception):
    """The home cannot be removed; the message says why, for the person."""


def _is_config(path: Path) -> bool:
    """A config.yaml Hermes wrote (it always stamps `_config_version`), or one holding only keys Hermes
    reads: a project's own config.yaml carries keys of its own."""
    try:
        document = parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, YamlError):
        return False  # an unreadable file proves nothing
    return "_config_version" in document or set(document) <= set(defaults())


def _is_auth_store(path: Path) -> bool:
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    return isinstance(document, dict) and isinstance(document.get("providers"), dict)


def _is_state_db(path: Path) -> bool:
    """A SQLite file with the tables the session store has had since its first version."""
    try:
        with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=1)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    except sqlite3.Error:
        return False
    return tables >= _STATE_TABLES


def _present(_path: Path) -> bool:
    return True


_MARKERS: Final[tuple[tuple[str, Callable[[Path], bool]], ...]] = (
    ("config.yaml", _is_config),
    ("auth.json", _is_auth_store),
    ("state.db", _is_state_db),
    ("hermes-agent/src/hermes/__init__.py", _present),  # the installer's checkout, in the home it made
    ("hermes-agent/hermes_cli/__init__.py", _present),  # `main`'s checkout there
    (DATA_REMOVED_RECORD, _present),
)


def marker(home: Path) -> str | None:
    """The first marker in `home` that carries Hermes's own content, else None."""
    return next((name for name, holds in _MARKERS if (home / name).is_file() and holds(home / name)), None)


def located(home: Path, code: Path, account: Path) -> Path:
    """The canonical home, unless emptying it would reach a filesystem root, the account's home or an
    ancestor of it, or the code being removed. Links in the path are followed: the checks are on the
    directory that would be emptied."""
    resolved = home.resolve()
    if resolved == Path(resolved.anchor) or account.resolve().is_relative_to(resolved):
        raise Refused(f"refusing to remove {resolved}: it is a filesystem root or contains your home folder")
    if resolved.is_relative_to(code.resolve()):
        raise Refused(f"refusing to remove {resolved}: it is inside the installation directory")
    return resolved


def data_home(home: Path, code: Path, account: Path) -> Path:
    """`located`, and a directory that is a Hermes home (or not there at all)."""
    resolved = located(home, code, account)
    if resolved.exists() and not resolved.is_dir():
        raise Refused(f"refusing to remove {resolved}: it is a file, not a Hermes home directory")
    if resolved.is_dir() and marker(resolved) is None:
        raise Refused(
            f"refusing to remove {resolved}: it has no Hermes config.yaml, state.db or auth.json, "
            "so it is not a Hermes home"
        )
    return resolved


def whole_home(home: Path, code: Path, account: Path) -> Path:
    """`data_home` for a wipe of the whole tree, which also refuses a home that is itself a link: the
    removal would fail on it only after the code was gone."""
    entry = Path(os.path.abspath(home))
    if entry.is_symlink() or entry.is_junction():
        raise Refused(
            f"refusing to remove {entry}: it is a link to {entry.resolve()}. "
            "Set HERMES_HOME to the real directory to remove it."
        )
    return data_home(home, code, account)
