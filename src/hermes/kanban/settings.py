"""The `kanban` section of a profile's `config.yaml`, parsed once into what each kanban verb and the dispatcher
need: the breaker's failure limit, the claim allowlist (`dispatch_profiles`).

`main` reads these keys from the effective config (defaults merged) except `dispatch_profiles`, which it
reads from the user's own file: the defaults hold a `None` placeholder that would fake the key's presence
and turn the allowlist fail-closed (`hermes_cli/kanban_db_dispatch.py` `_dispatch_profile_allowlist`).
"""

from collections.abc import Mapping
from pathlib import Path
from typing import Final

from hermes.core.json import JsonValue

type Tree = Mapping[str, JsonValue]

DEFAULT_FAILURE_LIMIT: Final = 2
FAIL_CLOSED: Final = (
    "none (fail-closed: kanban.dispatch_profiles is present but names no valid profile, or the config could not "
    "be read — omit the key to allow any)"
)


def _store(home: Path):
    from hermes.core.config.store import ConfigStore

    return ConfigStore.file(home / "config.yaml")


def effective(home: Path | None, environ: Mapping[str, str]) -> Tree | None:
    """The profile's effective config tree, or None without a home or a readable file."""
    if home is None:
        return None
    try:
        return _store(home).load(lookup=environ.get).data
    except Exception:  # an unreadable config reads as `main`'s empty one: the verb still answers
        return None


def user(home: Path | None, environ: Mapping[str, str]) -> Tree | None:
    """The user's own file, unmerged (None: no home, or unreadable)."""
    if home is None:
        return None
    try:
        return _store(home).load(lookup=environ.get).user
    except Exception:  # unreadable: the allowlist fails closed
        return None


def section(value: JsonValue) -> Tree:
    return value if isinstance(value, dict) else {}


def positive_whole(value: JsonValue, default: int) -> int:
    """A positive whole number (`main`'s `_positive_int`): anything else is the default."""
    try:
        parsed = int(value) if isinstance(value, int | float | str) and not isinstance(value, bool) else default
    except ValueError:
        return default
    return parsed if parsed >= 1 else default


def number(value: JsonValue, default: float) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else default


def failure_limit(tree: Tree | None) -> int:
    """`kanban.failure_limit` (2 when unset or not a positive whole number)."""
    return positive_whole(section(tree.get("kanban")).get("failure_limit"), DEFAULT_FAILURE_LIMIT) if tree else 2


def allowlist(own: Tree | None) -> frozenset[str] | None:
    """The profiles this home may claim for (`kanban.dispatch_profiles`): None when the key is absent (any);
    a present value is fail-closed (empty, null, an unreadable file: nothing)."""
    if own is None:
        return frozenset()
    kanban = own.get("kanban")
    if kanban is not None and not isinstance(kanban, dict):
        return frozenset()
    if not isinstance(kanban, dict) or "dispatch_profiles" not in kanban:
        return None
    raw = kanban["dispatch_profiles"]
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return frozenset()
    names = [str(n) for n in raw] if isinstance(raw, list) else str(raw).split(",")
    return frozenset(n.strip().lower() for n in names if n.strip())


def allowlist_summary(own: Tree | None) -> str:
    """`kanban diagnostics`' first line: `any`, the sorted names, or the fail-closed explanation."""
    allowed = allowlist(own)
    if allowed is None:
        return "any"
    return ", ".join(sorted(allowed)) if allowed else FAIL_CLOSED


__all__ = [
    "DEFAULT_FAILURE_LIMIT",
    "Tree",
    "allowlist",
    "allowlist_summary",
    "effective",
    "failure_limit",
    "number",
    "positive_whole",
    "section",
    "user",
]
