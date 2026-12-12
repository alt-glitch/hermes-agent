"""Explicit archive expiry. Consent covers one observed set of regular files."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from hermes.core import fs
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import curator_backup, curator_ledger, records, writes
from hermes.tools.knowledge.skills import curator_library as library
from hermes.tools.knowledge.skills.hub_sources import contained


@dataclass(frozen=True, slots=True)
class Member:
    relative: Path
    directory: bool
    version: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Archive:
    path: Path
    version: tuple[int, ...]
    members: tuple[Member, ...]


def _members(root: Path) -> tuple[Member, ...]:
    result: list[Member] = []
    stack = [root]
    while stack:
        for path in sorted(stack.pop().iterdir()):
            relative = path.relative_to(root)
            if path.is_symlink() or path.is_junction() or path.name in curator_backup._PRESERVE:
                raise ValueError(f"Cannot purge a linked or reserved entry: {path}")
            directory = path.is_dir()
            if directory:
                if path.name in records._TRANSIENT:
                    raise ValueError(f"Cannot recover a transient directory from the ledger: {path}")
                stack.append(path)
            elif not curator_backup._regular(path):
                raise ValueError(f"Cannot purge a special or shared file: {path}")
            result.append(Member(relative, directory, curator_backup._version(path)))
    return tuple(result)


def eligible(owner: ProfileOwner, days: int) -> list[Archive]:
    owner.check()
    if days <= 0:
        raise ValueError("Archive purge disabled.")
    folder = contained(owner.path, "skills/.archive")
    usage_path = contained(owner.path, "skills/.usage.json")
    if usage_path.exists() and not curator_backup._regular(usage_path):
        raise ValueError("Expected a regular skill usage file.")
    usage = records._read_usage(folder.parent)
    cutoff = time.time() - days * 86400
    result = []
    for name, path in library.archive_paths(folder.parent):
        if not library.safe_name(path.name):
            raise ValueError("Unsafe archived skill name.")
        row = usage.get(name)
        newest = path.stat().st_mtime
        if isinstance(row, dict) and row.get("state") == "archived" and (stamp := library.date(row.get("archived_at"))):
            newest = max(newest, stamp.timestamp())
        if newest < cutoff:
            library.check_tree(path)
            result.append(Archive(path, curator_backup._version(path), _members(path)))
    return result


def _remove(owner: ProfileOwner, archive: Archive, days: int, *, ledger: bool) -> None:
    path = archive.path
    holding = contained(owner.path, f"skills/.locks/purge-{uuid4().hex}")
    holding.parent.mkdir(exist_ok=True)
    files = [path / item.relative for item in archive.members if not item.directory]
    for item in files:
        if curator_ledger._target(owner.path, str(item)) != item:
            raise ValueError(f"Cannot recover this skill file: {item}")
    before = curator_ledger._capture(owner.path, files) if ledger else []
    owner.check()
    if curator_backup._version(path) != archive.version or _members(path) != archive.members:
        raise ValueError(f"Archived skill changed: {path}")
    # Claim exactly this package before deleting. An interrupted or failed capture
    # must be reversible without overwriting a replacement at its old location.
    try:
        fs.rename_exclusive(path, holding)
        owner.check()
        if curator_backup._version(holding)[:2] != archive.version[:2] or _members(holding) != archive.members:
            raise ValueError(f"Archived skill changed: {path}")
        if ledger and (len(before) != len(files) or not records.append_ledger(
            owner.path, "purge", path.name, before, [], {"ttl_days": days}, actor="user", durable=True
        )):
            raise ValueError("Could not record this purge.")
        # Delete only the reviewed files. Never traverse new arrivals.
        for member in reversed(archive.members):
            owner.check()
            target = holding / member.relative
            checked = contained(owner.path, target.relative_to(owner.path).as_posix())
            version = curator_backup._version(target)
            changed = version[:2] != member.version[:2] if member.directory else version != member.version
            if checked != target or changed:
                raise ValueError(f"Archived skill changed: {path}")
            if member.directory:
                target.rmdir()
            else:
                target.unlink()
        holding.rmdir()
    finally:
        if curator_backup._version(holding)[:2] == archive.version[:2]:
            fs.rename_exclusive(holding, path)


def purge(home: Home, owner: ProfileOwner, days: int, approved: list[Archive], *, ledger: bool,
          check: Callable[[], None] | None = None) -> None:
    owner.check()
    if home.path != owner.path:
        raise ValueError("The profile changed.")
    with writes.library_lock(owner.path), writes.target_locks(home.root, {item.path for item in approved}), \
            fs.FileLock.beside(contained(owner.path, "skills/.usage.json")):
        if eligible(owner, days) != approved:
            raise ValueError("Archived skills changed. Review the list again before purging.")
        for archive in approved:
            owner.check()
            if check is not None:
                check()
            _remove(owner, archive, days, ledger=ledger)
