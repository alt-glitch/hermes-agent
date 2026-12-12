"""Pre-consolidation and manual snapshots of the profile's skill library."""

import json
import os
import re
import stat
import tarfile
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes.core import fs
from hermes.core.config.views import CuratorBackupSection
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import records
from hermes.tools.knowledge.skills.hub_sources import contained

_ID = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}Z(?:-\d{2,})?")
_ARCHIVE = "skills.tar.gz"
_CRON = "cron-jobs.json"
_MANIFEST = "manifest.json"
# Archive and ledger are append-only recovery sources. Neither may move back in time.
_LOCKS = frozenset({".bundled_manifest.lock", ".usage.json.lock", ".curator_suppressed.lock", ".curator_state.lock"})
_PRESERVE = _LOCKS | frozenset({".archive", ".curator_ledger.jsonl", ".curator_backups", ".git", ".hub", ".locks"})


@dataclass(frozen=True, slots=True)
class Snapshot:
    path: Path
    reason: str
    size: int
    skills: int
    created_at: str
    cron_info: str
    versions: tuple[tuple[int, ...], ...]


def _version(path: Path) -> tuple[int, ...]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _folder(owner: ProfileOwner) -> Path:
    owner.check()
    return contained(owner.path, "skills/.curator_backups")


def _regular(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _listed(path: Path) -> Snapshot | None:
    if not _ID.fullmatch(path.name) or path.is_symlink() or path.is_junction() or not path.is_dir():
        return None
    archive, manifest = path / _ARCHIVE, path / _MANIFEST
    if not _regular(archive) or not _regular(manifest):
        return None
    try:
        datetime.strptime(path.name[:20], "%Y-%m-%dT%H-%M-%SZ")
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    size = archive.stat().st_size
    if (not isinstance(data, dict) or data.get("id") != path.name or data.get("archive") != _ARCHIVE
            or type(data.get("archive_bytes")) is not int or data.get("archive_bytes") != size or size <= 0
            or not isinstance(data.get("reason"), str) or type(data.get("skill_files")) is not int
            or data["skill_files"] < 0):
        return None
    cron = data.get("cron_jobs")
    cron = cron if isinstance(cron, dict) else {}
    if cron.get("backed_up"):
        note = f"{cron.get('jobs_count', 0)} (will be restored for skill-link fields only)"
    else:
        note = f"not in snapshot ({cron.get('reason', 'not captured')})"
    return Snapshot(path, data["reason"], size, data["skill_files"], str(data.get("created_at", "?")), note,
                    tuple(_version(item) for item in (path, archive, manifest, path / _CRON)))


def available(owner: ProfileOwner) -> list[Snapshot]:
    root = _folder(owner)
    if not root.is_dir():
        return []
    entries = [item for path in root.iterdir() if (item := _listed(path))]
    return sorted(entries, key=lambda item: (item.path.name[:20], int(item.path.name[21:] or "0")), reverse=True)


def _cron(owner: ProfileOwner, staging: Path, verify: Callable[[], None]) -> dict[str, Any]:
    info: dict[str, Any] = {"backed_up": False, "jobs_count": 0}
    try:
        path = contained(owner.path, "cron/jobs.json")
        if not _regular(path):
            return {**info, "reason": "no cron/jobs.json present"}
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return {**info, "reason": "could not read cron/jobs.json"}
    try:
        data = json.loads(raw)
        jobs = data.get("jobs") if isinstance(data, dict) else data
        info["jobs_count"] = len(jobs) if isinstance(jobs, list) else 0
    except (ValueError, RecursionError):
        info["parse_warning"] = "jobs.json was not valid JSON at snapshot time"
    verify()
    fs.atomic_write(staging / _CRON, raw, mode=0o600, create_only=True, before_replace=verify)
    return {**info, "backed_up": True}


def _pack(local: Path, archive: Path) -> int:
    count = 0

    def include(item: tarfile.TarInfo) -> tarfile.TarInfo | None:
        nonlocal count
        parts = Path(item.name).parts
        directories = parts if item.isdir() else parts[:-1]
        if _PRESERVE.intersection(parts) or records._TRANSIENT.intersection(directories):
            return None
        if not (item.isdir() or item.isfile() or item.issym() or item.islnk()):
            raise ValueError("Cannot snapshot special files in the skills library.")
        if item.isfile() and parts[-1] == "SKILL.md":
            count += 1
        return item

    with archive.open("xb") as stream:
        with tarfile.open(fileobj=stream, mode="w:gz", compresslevel=6) as output:
            for item in sorted(local.iterdir()):
                if item.name not in _PRESERVE:
                    output.add(item, arcname=item.name, filter=include)
        stream.flush()
        os.fsync(stream.fileno())
    return count


def _discard(directory: Path, identity: os.stat_result) -> None:
    """Never recursively remove a replacement or unrelated files next to a backup."""
    if not os.path.samestat(directory.lstat(), identity):
        return
    files = list(directory.iterdir())
    if not all(path.name in {_ARCHIVE, _CRON, _MANIFEST} and _regular(path) for path in files):
        return
    for path in files:
        if not os.path.samestat(directory.lstat(), identity):
            return
        path.unlink()
    directory.rmdir()


def _prune(owner: ProfileOwner, keep: int, protected: set[str], verify_root: Callable[[], None]) -> None:
    for snap in available(owner)[max(1, keep):]:
        if snap.path.name in protected:
            continue
        identity = snap.path.lstat()
        verify_root()
        if _listed(snap.path) == snap:
            _discard(snap.path, identity)


def snapshot(owner: ProfileOwner, options: CuratorBackupSection, reason: str, *,
             protect: str | None = None) -> Path:
    """Publish a complete, durable snapshot before considering removal of any earlier copy."""
    if not options.enabled:
        raise ValueError("backups are disabled via config (`curator.backup.enabled: false`); re-enable to snapshot")
    root = _folder(owner)
    root.mkdir(mode=0o700, exist_ok=True)
    root_identity = root.lstat()

    def verify_root() -> None:
        if not os.path.samestat(root_identity, _folder(owner).lstat()):
            raise ValueError("The skills backup folder changed.")

    locks = contained(root.parent, ".locks")
    locks.mkdir(mode=0o700, exist_ok=True)
    with fs.FileLock(contained(locks, "snapshot.lock"), timeout=120):
        verify_root()
        now = datetime.now(UTC)
        stamp = now.strftime("%Y-%m-%dT%H-%M-%SZ")
        destination = root / stamp
        suffix = 0
        while os.path.lexists(destination):
            suffix += 1
            destination = root / f"{stamp}-{suffix:02d}"
        staging = Path(tempfile.mkdtemp(dir=root, prefix=".writing-"))
        identity = staging.lstat()

        def verify() -> None:
            verify_root()
            if not os.path.samestat(identity, staging.lstat()):
                raise ValueError("The pending snapshot changed.")

        try:
            archive = staging / _ARCHIVE
            try:
                count = _pack(root.parent, archive)
            except tarfile.TarError:
                raise ValueError("Could not snapshot the skills library.") from None
            verify()
            manifest = {"id": destination.name, "archive": _ARCHIVE, "archive_bytes": archive.stat().st_size,
                        "skill_files": count, "created_at": now.isoformat(), "reason": reason,
                        "cron_jobs": _cron(owner, staging, verify)}
            fs.atomic_write(staging / _MANIFEST, json.dumps(manifest, indent=2, sort_keys=True), mode=0o600,
                            create_only=True, before_replace=verify)
            fs.fsync_dir(staging)
            verify()
            fs.rename_exclusive(staging, destination)
            fs.fsync_dir(root)
            fs.fsync_dir(root.parent)
        finally:
            with suppress(OSError):
                if os.path.samestat(root_identity, root.lstat()):
                    _discard(staging, identity)
        verify_root()
        _prune(owner, options.keep, {destination.name, protect or ""}, verify_root)
        return destination
