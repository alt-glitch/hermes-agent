"""The exclusion rule: what a backup leaves out and what an import does not restore, and why.

A path is named by its parts relative to the Hermes root (backup) or the target home (import). A
"profile home" is the root itself or `profiles/<name>/`; several rules hold only at a profile home's
top level, because the same name deeper down (a skill's `models/`) is the user's own data.
"""

from __future__ import annotations

from enum import Enum


class Left(Enum):
    """Why a path is left out. The value is what the user would be told."""

    REGENERABLE = "rebuilt on demand (dependencies, caches, bytecode)"
    NESTED_BACKUP = "a backup or snapshot itself"
    MACHINE = "belongs to this machine (installs, runtimes, locks, pids)"
    SECRET_CACHE = "a cache of secrets fetched from a vault"
    HOST = "owned by the host, not the agent"
    SIDECAR = "a SQLite journal; the database is copied consistently without it"
    STAGING = "an unfinished write"


# Directory names left out at any depth (`hermes-agent` only at the root: the code checkout).
_ANY_DEPTH_DIRS = {
    "__pycache__": Left.REGENERABLE,
    "node_modules": Left.REGENERABLE,
    ".venv": Left.REGENERABLE,
    "venv": Left.REGENERABLE,
    "site-packages": Left.REGENERABLE,
    ".cache": Left.REGENERABLE,
    ".tox": Left.REGENERABLE,
    ".nox": Left.REGENERABLE,
    ".pytest_cache": Left.REGENERABLE,
    ".mypy_cache": Left.REGENERABLE,
    ".ruff_cache": Left.REGENERABLE,
    ".git": Left.REGENERABLE,
    "checkpoints": Left.REGENERABLE,
    "backups": Left.NESTED_BACKUP,
    "state-snapshots": Left.NESTED_BACKUP,
    # Chromium profiles: locked SQLite while the browser runs, and a copy of the user's cookies.
    "browser-profiles": Left.MACHINE,
    "browser-profile": Left.SECRET_CACHE,
}
# Entries at a profile home's top level.
_HOME_TOP = {
    "models": Left.MACHINE,
    "runtimes": Left.MACHINE,
    "node": Left.MACHINE,
    "installs": Left.MACHINE,
    "tools": Left.MACHINE,
    "browser_profiles": Left.SECRET_CACHE,
    "bws_cache.json": Left.SECRET_CACHE,
    "bws_cache.enc.json": Left.SECRET_CACHE,
    "op_cache.json": Left.SECRET_CACHE,
    "photon-sidecar.json": Left.SECRET_CACHE,
}
# Entries at the Hermes root only.
_ROOT_TOP = {"hermes-agent": Left.MACHINE, "portal-recovery": Left.HOST, "lost+found": Left.HOST}
# `cache/` keeps the media the bots exchanged and the citations ledger; the rest is rebuilt.
KEPT_CACHE = frozenset({"images", "audio", "videos", "documents", "screenshots", "citations", "generated"})
_BRIDGE_LOGS = frozenset(
    (*parent, name) for parent in (("platforms", "whatsapp"), ("whatsapp",)) for name in ("bridge.log", "bridge.log.1")
)
_FILE_NAMES = {".backup.lock": Left.MACHINE, "gateway.pid": Left.MACHINE, "cron.pid": Left.MACHINE}
_FILE_PREFIXES = ("state.db.pre-update-emergency-", "state.db.replaced-")
SIDECARS = (".db-wal", ".db-shm", ".db-journal")
STAGE_PREFIX = ".hermes-backup-stage-"
# Restoring these would point this machine at another machine's processes and gateway state.
_IMPORT_KEEPS = frozenset({"gateway_state.json", "gateway.pid", "cron.pid", "gateway.lock", "processes.json"})


def home_relative(parts: tuple[str, ...]) -> tuple[str, ...]:
    """*parts* relative to the profile home they sit in."""
    return parts[2:] if len(parts) >= 3 and parts[0] == "profiles" else parts


def _staging(parts: tuple[str, ...]) -> bool:
    """A profile create's or import's unpublished tree, or a backup's own staging."""
    return (len(parts) >= 2 and parts[0] == "profiles" and parts[1].startswith(".") and ".staging-" in parts[1]) or any(
        p.startswith(STAGE_PREFIX) for p in parts
    )


def _home_tree(parts: tuple[str, ...]) -> Left | None:
    """Rules on a profile home's own layout."""
    inner = home_relative(parts)
    if not inner:
        return None
    if (top := _HOME_TOP.get(inner[0])) is not None:
        return top
    if inner in _BRIDGE_LOGS:
        return Left.MACHINE
    if inner[:2] == ("runtime", "provider-plugins"):
        return Left.REGENERABLE
    if len(inner) >= 2 and inner[0] == "cache" and inner[1] not in KEPT_CACHE:
        return Left.REGENERABLE
    return None


def directory(parts: tuple[str, ...]) -> Left | None:
    """Why the directory at *parts* (root-relative) is left out of a backup, or None."""
    name = parts[-1]
    if len(parts) == 1 and (root := _ROOT_TOP.get(name)) is not None:
        return root
    if (anywhere := _ANY_DEPTH_DIRS.get(name)) is not None:
        return anywhere
    if ".retired-wal-" in name:  # a WAL capture moves whole or not at all
        return Left.NESTED_BACKUP
    if _staging(parts):
        return Left.STAGING
    return _home_tree(parts)


def file(parts: tuple[str, ...]) -> Left | None:
    """Why the file at *parts* (root-relative, its directories already kept) is left out, or None."""
    name = parts[-1]
    if (named := _FILE_NAMES.get(name)) is not None:
        return named
    if name.endswith(SIDECARS):
        return Left.SIDECAR
    if name.endswith(".lease"):  # a kernel lease's record: whose process holds a lock, on this machine
        return Left.MACHINE
    if name.endswith((".pyc", ".pyo")):
        return Left.REGENERABLE
    if name.startswith(_FILE_PREFIXES):
        return Left.NESTED_BACKUP
    if _staging(parts):
        return Left.STAGING
    return _home_tree(parts)


def import_skip(parts: tuple[str, ...]) -> Left | None:
    """Why an archive member at *parts* (home-relative) is not restored, or None.

    Archives `main` wrote before an exclusion existed still carry these, so the import applies
    them itself."""
    if parts[-1] in _IMPORT_KEEPS or parts[-1].endswith(".lease"):
        return Left.MACHINE
    if parts[0] in ("portal-recovery", "lost+found"):
        return Left.HOST
    if parts[-1].endswith(SIDECARS):
        return Left.SIDECAR
    if _staging(parts):
        return Left.STAGING
    inner = home_relative(parts)
    if inner and inner[0] in ("installs", "tools"):
        return Left.MACHINE
    if len(inner) >= 2 and inner[0] == "cache" and inner[1] not in KEPT_CACHE:
        return Left.REGENERABLE
    return None
