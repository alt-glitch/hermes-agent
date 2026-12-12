"""Restore a whole curator snapshot, keeping archive, ledger, active locks and current job state."""

import json
import os
import shutil
import tarfile
import tempfile
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath

from hermes.core import fs
from hermes.core.config.views import CuratorBackupSection
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import curator_backup as backup
from hermes.tools.knowledge.skills import records, sync, writes
from hermes.tools.knowledge.skills.hub_sources import contained
from hermes.tools.scheduling import jobs


def _extract(snapshot: backup.Snapshot, into: Path) -> None:
    """Unpack only into a new private directory. Validate every name before extracting any member."""
    seen: set[Path] = set()
    with tarfile.open(snapshot.path / backup._ARCHIVE, mode="r:gz") as source:
        members = []
        for member in source:
            name = member.name
            path = Path(name)
            if (not path.parts or PureWindowsPath(name).anchor or ".." in path.parts or "\\" in name
                    or ":" in name or path in seen or not (member.isfile() or member.isdir()
                                                            or member.issym() or member.islnk())):
                raise ValueError("Unsafe or duplicate member in the snapshot.")
            seen.add(path)
            if len(path.parts) == 1 and name in backup._LOCKS:
                continue  # older snapshots included these files
            if backup._PRESERVE.intersection(path.parts):
                raise ValueError("The snapshot contains a reserved recovery path.")
            members.append(member)
        source.extractall(into, members=members, filter="data")
    for member in members:
        if member.issym() or member.islnk():
            link = into / member.name
            resolved = link.resolve(strict=True)
            if not resolved.is_relative_to(into.resolve()) or resolved.is_dir():
                raise ValueError("Unsafe skill link in the snapshot.")


def _excluded(path: Path) -> bool:
    return (path.name in backup._PRESERVE or (path.name in records._TRANSIENT and not path.is_symlink()
                                                and path.is_dir()))


def _content(folder: Path) -> Iterator[Path]:
    """The leaf files to exchange. Never follow a link in the current library or a cache tree."""
    for child in sorted(folder.iterdir()):
        if _excluded(child):
            continue
        if child.is_symlink() or child.is_junction() or not child.is_dir():
            yield child
        else:
            yield from _content(child)


@contextmanager
def _locked(home: Home, owner: ProfileOwner, ready: Path) -> Generator[None]:
    local = home.path / "skills"
    with (fs.FileLock(contained(local, ".curator_state.lock"), timeout=120),
          fs.FileLock(contained(local, sync.MANIFEST + ".lock"), timeout=120),
          writes.library_lock(home.path)):
        owner.check()
        targets = {local / file.parent.relative_to(root)
                   for root in (local, ready) for file in _content(root) if file.name == "SKILL.md"}
        with (writes.target_locks(home.root, targets),
              fs.FileLock(contained(local, ".usage.json.lock"), timeout=120)):
            owner.check()
            yield


def _move(source: Path, target: Path) -> None:
    if os.path.lexists(target):
        raise ValueError("A file appeared during rollback.")
    fs.rename_exclusive(source, target)


def _swap(local: Path, ready: Path, previous: Path, check: Callable[[], None]) -> None:
    """Move leaves, never a tree containing live state. Reverse partial publication on failure."""
    moved: list[tuple[Path, Path, os.stat_result]] = []
    created: list[Path] = []
    old_dirs: set[Path] = set()
    try:
        for source, target in ((local, previous), (ready, local)):
            for file in _content(source):
                check()
                relative = file.relative_to(source)
                dest = target / relative
                if source == local:
                    old_dirs.update(local / path for path in relative.parents if path.parts)
                for parent in reversed(relative.parents):
                    if not parent.parts:
                        continue
                    folder = contained(target, parent.as_posix())
                    if not folder.exists():
                        folder.mkdir(mode=0o700)
                        created.append(folder)
                # Register the inverse before rename. An interrupt can arrive on its return.
                moved.append((dest, file, file.lstat()))
                _move(file, dest)
        check()
        fs.fsync_dir(local)
    except BaseException:
        for file, original, identity in reversed(moved):
            check()
            if os.path.lexists(original) and os.path.samestat(identity, original.lstat()):
                continue
            if not os.path.samestat(identity, file.lstat()):
                raise ValueError("A published skill changed during rollback. Recovery files were retained.") from None
            _move(file, original)
        for folder in reversed(created):
            with suppress(OSError):
                folder.rmdir()
        raise
    for folder in sorted(old_dirs, reverse=True):
        with suppress(OSError):
            folder.rmdir()


def _links(home: Home, snapshot: backup.Snapshot, check: Callable[[], None]) -> str:
    saved = snapshot.path / backup._CRON
    if not backup._regular(saved):
        return ""
    data = json.loads(saved.read_text(encoding="utf-8-sig"))
    rows = data.get("jobs") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError("Invalid cron backup")
    by_id = {row["id"]: row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]}
    if not by_id:
        return ""
    if not backup._regular(contained(home.path, "cron/jobs.json")):
        return f"cron links: {len(by_id)} backed-up job(s) no longer exist (skipped)"
    changed = same = 0
    with jobs.Store(home, lambda: datetime.now(UTC)).editing() as live:
        check()
        for job in live.records():
            key = job.get("id")
            if not isinstance(key, str) or (saved_job := by_id.pop(key, None)) is None:
                continue
            if all(job.get(field) == saved_job.get(field) for field in ("skills", "skill")):
                same += 1
                continue
            for field in ("skills", "skill"):
                if saved_job.get(field) is None:
                    job.pop(field, None)
                else:
                    job[field] = saved_job[field]
            changed += 1
        check()
        live.changed = bool(changed)
    report = [(changed, "job(s) had skill links restored"),
              (len(by_id), "backed-up job(s) no longer exist (skipped)"), (same, "already matched")]
    return "cron links: " + ", ".join(f"{count} {label}" for count, label in report if count)


def restore(home: Home, owner: ProfileOwner, options: CuratorBackupSection, target: backup.Snapshot) -> str:
    """Recheck the chosen snapshot after consent. Preserve the previous library before publishing."""
    local = home.path / "skills"
    root = backup._folder(owner)
    if home.path != owner.path or target.path.parent != root:
        raise ValueError("The profile changed.")
    with fs.FileLock(contained(local, ".locks/snapshot.lock"), timeout=120):
        owner.check()
        if backup._listed(target.path) != target:
            raise ValueError("The selected snapshot changed.")
        work = Path(tempfile.mkdtemp(dir=root, prefix=".rollback-unrestored-"))
        identity = work.lstat()
        keep = False

        def check() -> None:
            owner.check()
            if not os.path.samestat(identity, work.lstat()):
                raise ValueError("The staging folder changed during rollback.")

        def check_selected() -> None:
            check()
            if backup._folder(owner) != root or backup._listed(target.path) != target:
                raise ValueError("The selected snapshot or profile changed during rollback.")

        try:
            ready, previous = work / "incoming", work / "previous"
            ready.mkdir()
            previous.mkdir()
            try:
                _extract(target, ready)
            except (tarfile.TarError, EOFError, OSError, RecursionError):
                raise ValueError("Could not safely extract the selected skill snapshot.") from None
            with _locked(home, owner, ready):
                check_selected()
                try:
                    backup.snapshot(owner, options, f"pre-rollback to {target.path.name}", protect=target.path.name)
                except (OSError, ValueError):
                    raise ValueError("pre-rollback safety snapshot failed. Current skills were not changed.") from None
                check_selected()
                keep = True
                try:
                    _swap(local, ready, previous, check)
                except (OSError, ValueError) as error:
                    raise ValueError(f"{error} Recovery files retained at {work}.") from error
                keep = False
            try:
                check_selected()
                note = _links(home, target, check_selected)
            except (OSError, ValueError, RecursionError, jobs.StoreError):
                note = "cron links: error — the current job links could not be restored"
            return f"restored from snapshot {target.path.name}" + (f"; {note}" if note else "")
        finally:
            if not keep and os.path.samestat(identity, work.lstat()):
                shutil.rmtree(work)
