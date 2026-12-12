"""`hermes checkpoints`: the store's status, retention prune, and clearing; and the unattended prune
a host runs at most once per `checkpoints.min_interval_hours` (`.last_prune`).

A project is pruned when its last snapshot is older than the retention, or (only when asked, never
unattended) when its directory is observably gone: the parent is there, is the directory the
project lived in (same device and inode as recorded), and holds something else or is a mount
point. A missing directory alone may be an unplugged drive or a share behind a VPN.
"""

import contextlib
import logging
import math
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.agent.checkpoints.retention import Pruner
from hermes.agent.checkpoints.shadow_git import (
    INDEXES,
    LEGACY_PREFIX,
    PROJECTS,
    PRUNE_MARKER,
    STORE,
    GitError,
    dir_size,
    ref_name,
)
from hermes.agent.checkpoints.store import CheckpointError, CheckpointStore
from hermes.core.scalars import parse_float

if TYPE_CHECKING:
    from hermes.agent.checkpoints.policy import CheckpointPolicy

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ProjectStatus:
    hash: str
    workdir: str
    exists: bool
    created_at: float | None
    last_touch: float | None
    commits: int


@dataclass(frozen=True, slots=True)
class ShadowRepo:
    """A project repository of the layout before the shared store, still under the base."""

    path: str
    workdir: str | None
    exists: bool


@dataclass(frozen=True, slots=True)
class LegacyArchive:
    name: str
    size_bytes: int
    mtime: float


@dataclass(frozen=True, slots=True)
class StoreStatus:
    base: str
    store_size_bytes: int = 0
    legacy_size_bytes: int = 0
    total_size_bytes: int = 0
    projects: tuple[ProjectStatus, ...] = ()
    pre_v2_projects: tuple[ShadowRepo, ...] = ()
    legacy_archives: tuple[LegacyArchive, ...] = ()

    @property
    def project_count(self) -> int:
        return len(self.projects)


@dataclass(slots=True)
class PruneResult:
    scanned: int = 0
    deleted_orphan: int = 0
    deleted_stale: int = 0
    errors: int = 0
    bytes_freed: int = 0
    skipped: bool = field(default=False)     # the unattended prune ran less than its interval ago


def status(store: CheckpointStore) -> StoreStatus:
    base = store.base
    if not base.exists():
        return StoreStatus(str(base))
    projects = []
    if (store.store / "HEAD").exists():
        for meta in store.projects():
            workdir = str(meta.get("workdir") or "")
            count = store.git.out(["rev-list", "--count", ref_name(meta["_hash"])], base)
            projects.append(ProjectStatus(meta["_hash"], workdir, bool(workdir) and Path(workdir).exists(),
                                          _timestamp(meta.get("created_at")), _timestamp(meta.get("last_touch")),
                                          int(count) if count.isdigit() else 0))
    legacy = tuple(LegacyArchive(c.name, dir_size(c), _mtime(c)) for c in sorted(base.iterdir())
                   if c.is_dir() and c.name.startswith(LEGACY_PREFIX))
    return StoreStatus(str(base), dir_size(store.store) if store.store.exists() else 0,
                       sum(a.size_bytes for a in legacy), dir_size(base), tuple(projects),
                       tuple(ShadowRepo(str(r["path"]), r["workdir"], r["exists"]) for r in _shadow_repos(base)),
                       legacy)


def prune(store: CheckpointStore, *, retention_days: int = 7, delete_orphans: bool = True,
          max_total_size_mb: int = 0, orphan_allowlist: set[str] | None = None) -> PruneResult:
    """Delete stale (and orphan) projects, then repack and fit the store under the size cap.
    *orphan_allowlist* binds orphan deletion to the hashes and paths a confirmation showed."""
    result = PruneResult()
    if not store.base.exists():
        return result
    before = dir_size(store.base)
    try:
        with store.locked():
            _sweep(store, result, retention_days, delete_orphans, max_total_size_mb, orphan_allowlist)
    except (CheckpointError, OSError) as exc:
        result.errors += 1
        logger.warning("Checkpoint maintenance stopped: %s", exc)
    result.bytes_freed = max(result.bytes_freed, before - dir_size(store.base))
    return result


def _sweep(store: CheckpointStore, result: PruneResult, retention_days: int, delete_orphans: bool,
           max_total_size_mb: int, allow: set[str] | None) -> None:
    cutoff = time.time() - retention_days * 86400 if retention_days > 0 else 0.0
    for child in sorted(store.base.iterdir()):
        if child.is_dir() and child.name.startswith(LEGACY_PREFIX) and retention_days > 0 and _mtime(child) < cutoff:
            _delete_tree(child, result, stale=True)
    for repo in _shadow_repos(store.base):
        result.scanned += 1
        orphan = delete_orphans and not repo["unreadable"] and (allow is None or str(repo["path"]) in allow) and (
            repo["workdir"] is None or _observably_gone(repo["workdir"], None, None, need_identity=False))
        newest = max((_mtime(p) for p in repo["path"].rglob("*")), default=0.0)
        if orphan or (retention_days > 0 and 0 < newest < cutoff):
            _delete_tree(repo["path"], result, stale=not orphan)
    if not (store.store / "HEAD").exists():
        return
    for meta in store.projects():
        key, workdir = meta["_hash"], str(meta.get("workdir") or "")
        result.scanned += 1
        dev, ino = (v if isinstance(v, int) and not isinstance(v, bool) else None
                    for v in (meta.get("workdir_parent_dev"), meta.get("workdir_parent_ino")))
        orphan = delete_orphans and (allow is None or key in allow) and (
            not workdir or _observably_gone(workdir, dev, ino, need_identity=True))
        touched = _timestamp(meta.get("last_touch")) or 0.0
        if not orphan and not (retention_days > 0 and 0 < touched < cutoff):
            continue
        if not store.git.run(["update-ref", "-d", ref_name(key)], store.base).ok:
            result.errors += 1
            return
        for path in (store.store / INDEXES / key, store.store / PROJECTS / f"{key}.json"):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
        result.deleted_orphan += orphan
        result.deleted_stale += not orphan
    pruner = Pruner(store.git, store.base)
    try:
        if result.deleted_orphan + result.deleted_stale or pruner.gc_pending():
            pruner.reclaim()
        if not pruner.enforce_size(max_total_size_mb * 1024 * 1024):
            result.errors += 1
            logger.warning("Checkpoint store remains over its size cap; minimum history retained")
    except (GitError, OSError) as exc:
        result.errors += 1
        logger.warning("Checkpoint pruning stopped: %s", exc)


def auto_prune(store: CheckpointStore, policy: CheckpointPolicy) -> PruneResult:
    """The unattended prune (`checkpoints.auto_prune`): never orphans, at most once per interval.
    The interval is claimed before pruning, so a prune that dies costs one skipped interval, not
    a `git gc` every tick. Never raises."""
    marker = store.base / PRUNE_MARKER
    if not policy.auto_prune or not store.base.exists():
        return PruneResult(skipped=not policy.auto_prune)
    now = time.time()
    with contextlib.suppress(OSError, ValueError):
        if now - float(marker.read_text(encoding="utf-8-sig").strip()) < policy.min_interval_hours * 3600:
            return PruneResult(skipped=True)
    with contextlib.suppress(OSError):
        marker.write_text(str(now), encoding="utf-8")
    return prune(store, retention_days=policy.retention_days, delete_orphans=False,
                 max_total_size_mb=policy.limits.max_total_size_mb)


def footprint_notice(store: CheckpointStore, policy: CheckpointPolicy) -> str | None:
    """`main`'s one line when checkpoints are on and the base is at or over its size cap."""
    cap = policy.limits.max_total_size_mb
    if not policy.enabled or cap <= 0:
        return None
    size = dir_size(store.base)
    if size < cap * 1024 * 1024:
        return None
    count = len(store.projects()) if (store.store / "HEAD").exists() else 0
    return (f"Filesystem checkpoints (/rollback) are on: {format_bytes(size)} across {count} project(s), "
            f"above the {cap} MB "
            "cap (one snapshot per project is always kept). Not using /rollback? `hermes config set "
            "checkpoints.enabled false` then `hermes checkpoints clear`; or lower `checkpoints.retention_days`.")


def clear(store: CheckpointStore) -> int | None:
    """Delete the whole base (every project's history). Bytes freed, or None when it could not."""
    if not store.base.exists():
        return 0
    size = dir_size(store.base)
    try:
        with store.locked():
            shutil.rmtree(store.base, onexc=_writable_retry)
    except (CheckpointError, OSError) as exc:
        logger.warning("Could not clear checkpoint base %s: %s", store.base, exc)
        return None
    return size


def clear_legacy(store: CheckpointStore) -> PruneResult:
    """Delete the `legacy-*` archives; `deleted_stale` counts them."""
    result = PruneResult()
    if not store.base.exists():
        return result
    try:
        with store.locked():
            for child in sorted(store.base.iterdir()):
                if child.is_dir() and child.name.startswith(LEGACY_PREFIX):
                    _delete_tree(child, result, stale=True)
    except (CheckpointError, OSError) as exc:
        result.errors += 1
        logger.warning("Could not clear legacy archives: %s", exc)
    return result


def _delete_tree(path: Path, result: PruneResult, *, stale: bool) -> None:
    size = dir_size(path)
    try:
        shutil.rmtree(path, onexc=_writable_retry)
    except OSError as exc:
        result.errors += 1
        logger.warning("Failed to delete %s: %s", path, exc)
        return
    result.bytes_freed += size
    result.deleted_stale += stale
    result.deleted_orphan += not stale


def _writable_retry(func: Any, path: str, exc: BaseException) -> None:
    """git writes its objects read-only."""
    if not isinstance(exc, PermissionError) or os.path.islink(path):
        raise exc  # in particular, do not chmod a symlink target when rmtree rejects the link
    os.chmod(path, 0o700)
    func(path)


def _observably_gone(workdir: str, dev: int | None, ino: int | None, *, need_identity: bool) -> bool:
    path = Path(workdir)
    try:
        if path.exists() or path.parent == path or not path.parent.is_dir():
            return False
        if dev is not None and ino is not None:
            st = path.parent.stat()
            if (st.st_dev, st.st_ino) != (dev, ino):
                return False          # another directory shows at that path: a detached volume
        elif need_identity:
            return False
        with os.scandir(path.parent) as entries:
            if next(entries, None) is not None:
                return True
        return os.path.ismount(path.parent)
    except OSError:
        return False


def _shadow_repos(base: Path) -> list[dict[str, Any]]:
    if not base.exists():
        return []
    found = []
    for child in sorted(base.iterdir()):
        if not child.is_dir() or child.name == STORE or child.name.startswith(LEGACY_PREFIX) \
                or not (child / "HEAD").exists():
            continue
        workdir, unreadable = None, False
        if (marker := child / "HERMES_WORKDIR").exists():
            try:
                workdir = marker.read_text(encoding="utf-8-sig").strip()
            except (OSError, UnicodeDecodeError):
                unreadable = True
        found.append({"path": child, "workdir": workdir, "unreadable": unreadable,
                      "exists": bool(workdir) and Path(workdir).exists()})
    return found


def _timestamp(value: object) -> float | None:
    """A corrupt timestamp cannot make rollback history eligible for deletion."""
    try:
        stamp = parse_float(value, math.nan)
    except OverflowError:
        return None
    return None if math.isnan(stamp) else stamp


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def format_bytes(size: float) -> str:
    if size < 1024:
        return f"{int(size)} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024:
            return f"{size:.1f} {unit}"
    return f"{size / 1024:.1f} TB"
