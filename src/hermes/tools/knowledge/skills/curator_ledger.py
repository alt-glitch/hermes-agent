"""Curator audit and operator recovery. Every writer uses the same ledger and library locks."""

import hashlib
import json
import os
import re
import tarfile
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

from hermes.core import fs
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import curator_backup, records, sync, writes
from hermes.tools.knowledge.skills import curator_library as library
from hermes.tools.knowledge.skills.hub_sources import contained

_HASH = re.compile("[a-f0-9]{64}")
_GRACE = 3600  # A captured file may not have its ledger row yet.


def _path(home: Path) -> Path:
    log = contained(home, "skills/.curator_ledger.jsonl")
    if os.path.lexists(log) and not curator_backup._regular(log):
        raise ValueError("Expected a regular skill ledger file.")
    return log


def _row(line: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def entries(home: Path, skill: str | None = None) -> Iterator[dict[str, Any]]:
    log = _path(home)
    if log.is_file():
        for line in reversed(log.read_bytes().splitlines()):
            row = _row(line)
            if row is not None and (not skill or row.get("skill") == skill):
                yield row


def _files(row: dict[str, Any], section: str) -> dict[str, str]:
    items = row.get(section, [])
    if not isinstance(items, list):
        raise ValueError("Invalid skill history.")
    files: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid skill history item.")
        path, digest = item.get("path"), item.get("sha256")
        if (not isinstance(path, str) or not path or path in files or not isinstance(digest, str)
                or not _HASH.fullmatch(digest)):
            raise ValueError("Invalid skill file or digest.")
        files[path] = digest
    return files


def _compact(raw: bytes) -> tuple[int, bytes, set[str] | None]:
    kept: list[bytes] = []
    referenced: set[str] = set()
    malformed, count = False, 0
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = _row(line)
        if row is None:
            malformed = True
            kept.append(line)
            continue
        try:
            before, after = _files(row, "before"), _files(row, "after")
        except ValueError:
            malformed = True
            kept.append(line)
            continue
        count += 1
        same = set() if row.get("action") == "pre-rollback" else {
            path for path, digest in before.items() if digest == after.get(path)}
        for section, files in (("before", before), ("after", after)):
            referenced.update(digest for path, digest in files.items() if path not in same)
            if same:
                row[section] = [item for item in row[section] if item["path"] not in same]
        kept.append(json.dumps(row, ensure_ascii=False).encode() if same else line)
    return count, b"".join(line + b"\n" for line in kept), None if malformed else referenced


def compact(owner: ProfileOwner) -> tuple[int, int, int, int, int]:
    """Drop unchanged pairs, then collect stale, unreferenced blobs only on a fully readable ledger."""
    owner.check()
    path = _path(owner.path)
    if not path.exists():
        return 0, 0, 0, 0, 0
    with writes.library_lock(owner.path), records.ledger_lock(owner.path):
        owner.check()
        path = _path(owner.path)
        version = curator_backup._version(path)
        raw = path.read_bytes()
        rows, result, references = _compact(raw)

        def check() -> None:
            owner.check()
            if curator_backup._version(path) != version:
                raise ValueError("The skill ledger changed during compaction.")

        check()
        if result != raw:
            fs.atomic_write(path, result, mode=0o600, follow_symlinks=False, before_replace=check)
            version = curator_backup._version(path)
        deleted = freed = 0
        blobs = contained(owner.path, ".curator_backups/blobs")
        deadline = time.time() - _GRACE
        if references is not None and blobs.is_dir():
            for blob in blobs.iterdir():
                if not _HASH.fullmatch(blob.name) or blob.name in references or not curator_backup._regular(blob):
                    continue
                info = blob.lstat()
                if info.st_mtime > deadline:
                    continue
                check()
                with suppress(OSError):
                    if os.path.samestat(info, blob.lstat()):
                        blob.unlink()
                        deleted += 1
                        freed += info.st_size
        return rows, len(raw), len(result), deleted, freed


def _target(home: Path, raw: str) -> Path:
    """Even a hand-edited ledger cannot restore credentials, control files, or another profile."""
    local = home / "skills"
    relative = Path(raw).relative_to(local)
    parts = relative.parts
    if parts and parts[0] == ".archive":
        parts = parts[1:]
    if (len(parts) < 2 or parts[0].startswith(".") or ".." in parts
            or curator_backup._PRESERVE.intersection(parts) or records._TRANSIENT.intersection(parts[:-1])):
        raise ValueError("Ledger entry is outside a skill package.")
    path = contained(home, "skills/" + relative.as_posix())
    if os.path.lexists(path) and not curator_backup._regular(path):
        raise ValueError(f"Cannot restore a non-regular file: {path}")
    return path


def _read_blob(home: Path, digest: str) -> bytes:
    path = contained(home, f".curator_backups/blobs/{digest}")
    if not curator_backup._regular(path):
        raise ValueError(f"missing blob {digest}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"damaged blob {digest}")
    return data


def _capture(home: Path, files: list[Path]) -> list[dict[str, str]]:
    result = []
    for file in files:
        if file.exists():
            digest = records.store_blob(home, file.read_bytes())
            _read_blob(home, digest)
            result.append({"path": str(file), "sha256": digest})
    return result


def _restore(owner: ProfileOwner, entry: dict[str, Any], before: dict[str, str], paths: list[Path]) -> str:
    home = owner.path
    versions = {path: curator_backup._version(path) for path in paths}
    skill = str(entry.get("skill") or "?")
    key = entry["id"]
    payload = {path: _read_blob(home, digest) for path, digest in before.items()}

    def unchanged(path: Path) -> None:
        owner.check()
        if _target(home, str(path)) != path or versions[path] != curator_backup._version(path):
            raise ValueError(f"File changed during rollback: {path}")

    safety = _capture(home, paths)
    for path in paths:
        unchanged(path)
    if find(home, key) != entry:
        raise ValueError("The selected ledger entry changed.")
    safety_id = records.append_ledger(home, "pre-rollback", skill, safety, safety, {"rollback_target": key},
                                      actor="user", durable=True)
    if not safety_id:
        raise ValueError("Pre-rollback safety capture failed.")
    restored = removed = 0
    for path in paths:
        unchanged(path)
        if (data := payload.get(str(path))) is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            fs.atomic_write(path, data, follow_symlinks=False, create_only=not versions[path],
                            before_replace=lambda path=path: unchanged(path))
            restored += 1
        elif versions[path]:
            path.unlink()
            removed += 1
    after = [{"path": name, "sha256": digest} for name, digest in before.items()]
    records.append_ledger(home, "rollback", skill, safety, after,
                          {"rollback_target": key, "restored": restored, "removed": removed},
                          actor="user", durable=True)
    return (f"rolled back entry {key} ({entry.get('action')} on '{skill}'): {restored} file(s) restored, "
            f"{removed} removed. Safety entry {safety_id} captured the pre-rollback state.")


def touched(entry: dict[str, Any]) -> int:
    return len(_files(entry, "before").keys() | _files(entry, "after").keys())


def find(home: Path, key: str) -> dict[str, Any] | None:
    return next((row for row in entries(home) if row.get("id") == key), None)


def _fill(owner: ProfileOwner, skill: str, root: Path, before: dict[str, str]) -> None:
    """Older removals captured only SKILL.md. Supplement missing files from the latest snapshot."""
    options = curator_backup.available(owner)
    if not options:
        return
    local = owner.path / "skills"
    relative = root.relative_to(local)
    prefixes = [relative.as_posix()] if relative.parts[0] != ".archive" else []
    prefixes.extend(name for name in (skill, re.sub(r"-\d{14}(?:\d{5})?$", "", skill)) if library.safe_name(name))
    chosen = options[0]
    result: dict[str, str] = {}
    with tarfile.open(chosen.path / "skills.tar.gz", "r:gz") as archive:
        members = {item.name: item for item in archive if item.isfile()}
        # Prefer an exact category over a similarly named package elsewhere.
        prefix = next((name + "/" for name in prefixes if name + "/SKILL.md" in members), None)
        if prefix is None:
            return
        for name, item in members.items():
            if not name.startswith(prefix) or "\\" in name or ":" in name:
                continue
            suffix = Path(name.removeprefix(prefix))
            if suffix.is_absolute() or ".." in suffix.parts or suffix.name == "SKILL.md":
                continue
            path = root / suffix
            if str(path) in before or os.path.lexists(path) or _target(owner.path, str(path)) != path:
                continue
            source = archive.extractfile(item)
            if source is not None:
                with source:
                    owner.check()
                    result[str(path)] = records.store_blob(owner.path, source.read())
    if curator_backup._listed(chosen.path) == chosen:
        before.update(result)


def rollback(home: Home, owner: ProfileOwner, entry: dict[str, Any]) -> str:
    owner.check()
    if home.path != owner.path:
        raise ValueError("The profile changed.")
    before = _files(entry, "before")
    names = sorted(before.keys() | _files(entry, "after").keys())
    paths = [_target(home.path, name) for name in names]
    if any(str(path) != name for path, name in zip(paths, names, strict=True)) or len(set(paths)) != len(paths):
        raise ValueError("Ledger paths must be unique, absolute skill paths.")
    local = home.path / "skills"
    with fs.FileLock(contained(local, sync.MANIFEST + ".lock")), writes.library_lock(home.path):
        owner.check()
        # A peer may refer to the same skill through a link. Include every possible skill root.
        roots = {parent for path in paths for parent in path.parents
                 if parent.is_relative_to(local) and parent != local}
        with writes.target_locks(home.root, roots), records.ledger_lock(owner.path):
            owner.check()
            for path in paths:
                _target(home.path, str(path))
            if entry.get("action") in ("delete", "archive", "purge"):
                package = next((path.parent for path in paths if path.name == "SKILL.md" and str(path) in before), None)
                if package is not None:
                    # Corrupt or unavailable snapshots must not prevent recovery from the ledger itself.
                    with suppress(OSError, ValueError, EOFError, tarfile.TarError):
                        _fill(owner, str(entry.get("skill") or ""), package, before)
                    paths.extend(Path(name) for name in sorted(before.keys() - set(names)))
                    owner.check()
            return _restore(owner, entry, before, paths)
