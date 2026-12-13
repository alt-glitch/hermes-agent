"""Install a reviewed skill, or retire its active copy, without replacing other skills.

The incoming folder stays under .hub (excluded from discovery) until its scan and revision
both pass. The active-directory rename is undone if writing the lock fails. Removed folders
stay under .hub/removed so a user's edits to the package are recoverable.
"""

import hashlib
import json
import tempfile
from collections.abc import Generator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes.core.fs import FileLock, read_regular_bytes, write_json
from hermes.core.home import Home
from hermes.tools.knowledge.skills import edits, guard, hub_sources, records, writes
from hermes.tools.knowledge.skills.catalog import load_catalog
from hermes.tools.knowledge.skills.hub_sources import Package, contained, install_dir, relative_path
from hermes.tools.knowledge.skills.settings import SkillSettings
from hermes.tools.knowledge.skills.sync import MANIFEST
from hermes.tools.net import UrlPolicy


class Conflict(ValueError):
    """The reviewed package or install target changed."""


@dataclass(frozen=True, slots=True)
class Review:
    verdict: str
    findings: tuple[str, ...]
    trust: str

    def check(self, force: bool) -> None:
        if self.trust != "builtin" and self.verdict == "dangerous":
            raise ValueError("Blocked by the skill security scan. Dangerous third-party skills cannot be installed.")
        if self.trust == "community" and self.verdict == "caution" and not force:
            raise ValueError("The security scan found risks. Check the findings before using --force.")


def _stage(folder: Path, package: Package) -> Review:
    folder.mkdir()
    for relative, data in package.files.items():
        if relative_path(relative) != relative:
            raise ValueError(f"Invalid path in skill package: {relative!r}.")
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as stream:
            stream.write(data)
    verdict, findings = guard.scan(folder)
    summary = tuple(f"{f.severity} · {f.file}:{f.line} · {f.description}" for f in findings)
    return Review(verdict, summary, package.offer.trust)


def review(package: Package) -> Review:
    with tempfile.TemporaryDirectory() as directory:
        return _stage(Path(directory) / "skill", package)


def _state(local: Path) -> dict[str, Any]:
    path = contained(local, ".hub/lock.json")
    try:
        value = json.loads(read_regular_bytes(path, follow_symlinks=False).decode("utf-8-sig"))
    except FileNotFoundError:
        return {"version": 1, "installed": {}}
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("Cannot read skills/.hub/lock.json. The file has not been changed.") from None
    if (not isinstance(value, dict) or value.get("version", 1) != 1 or not isinstance(value.get("installed"), dict)
            or not all(isinstance(row, dict) for row in value["installed"].values())):
        raise ValueError("Unrecognized skills/.hub/lock.json format.")
    return value


def installed(local: Path) -> Mapping[str, Mapping[str, Any]]:
    return _state(local)["installed"]


@contextmanager
def _locked(home: Home, settings: SkillSettings, name: str) -> Generator[dict[str, Any]]:
    local = settings.local
    hub = contained(local, ".hub")
    hub.mkdir(parents=True, exist_ok=True)
    with (FileLock(contained(hub, "install.lock"), timeout=600), FileLock.beside(local / MANIFEST, timeout=120),
          writes.locked(edits.Skills(settings, home.root, home.profile.name, scan=False), [name])):
        yield _state(local)


def _audit(local: Path, action: str, name: str, row: Mapping[str, Any], extra: str) -> None:
    with suppress(OSError, ValueError):
        now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        source = f"{row.get('source', '')}:{row.get('trust_level', '')}"
        verdict = row.get("scan_verdict") if action != "UNINSTALL" else "n/a"
        with contained(local, ".hub/audit.log").open("a", encoding="utf-8") as stream:
            stream.write(f"{now} {action} {name} {source} {verdict} {extra}\n")


def _move(local: Path, state: dict[str, Any], source: Path, destination: Path) -> None:
    source.rename(destination)
    try:
        write_json(contained(local, ".hub/lock.json"), state)
    except BaseException:
        destination.rename(source)
        raise


def _row(package: Package, checked: Review, relative: str) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    return {"identifier": package.offer.identifier, "source": package.source, "trust_level": checked.trust,
            "scan_verdict": checked.verdict, "install_path": relative, "content_hash": package.content_hash,
            "installed_at": now, "updated_at": now, "metadata": dict(package.offer.metadata),
            "files": sorted(package.files)}


def _backup(local: Path, name: str) -> Path:
    removed = contained(local, ".hub/removed")
    removed.mkdir(exist_ok=True)
    return Path(tempfile.mkdtemp(dir=removed)) / name


def install(home: Home, settings: SkillSettings, package: Package, revision: str, *,
            category: str = "", force: bool = False) -> Path:
    if package.revision != revision:
        raise Conflict("Skill files changed. Preview the new package before installing it.")
    name, local = package.name, settings.local
    if relative_path(name) != name or "/" in name or any(ord(char) < 32 for char in name):
        raise ValueError("Invalid skill name.")
    parent = category.strip() or package.offer.category
    relative = f"{relative_path(parent)}/{name}" if parent else name
    with _locked(home, settings, name) as state:
        target = install_dir(local, relative, name)
        if name in state["installed"] or target.exists() or load_catalog(settings).lookup(name):
            raise Conflict(f"A skill or folder named {name!r} already exists.")
        if any((folder / "SKILL.md").exists() for folder in target.parents if folder.is_relative_to(local)):
            raise Conflict("A category cannot be inside another skill.")
        with tempfile.TemporaryDirectory(dir=local / ".hub") as directory:
            staged = Path(directory) / name
            checked = _stage(staged, package)
            checked.check(force)
            row = _row(package, checked, relative)
            state["installed"][name] = row
            target.parent.mkdir(parents=True, exist_ok=True)
            _move(local, state, staged, target)
        _audit(local, "INSTALL", name, row, package.content_hash)
        records.record_installed(local, name)
    return target


def uninstall(home: Home, settings: SkillSettings, name: str, revision: str | None = None) -> Path | None:
    if relative_path(name) != name or "/" in name:
        raise ValueError("Invalid skill name.")
    local = settings.local
    with _locked(home, settings, name) as state:
        row = state["installed"].pop(name, None)
        if row is None:
            raise ValueError(f"{name!r} is not a hub-installed skill.")
        target = install_dir(local, row.get("install_path"), name)
        backup: Path | None = None
        if target.exists():
            md = contained(target, "SKILL.md")
            if not md.is_file():
                raise Conflict("The install path no longer holds this skill.")
            if revision is not None and writes.document(md)[1] != revision:
                raise Conflict("The installed skill changed. Reopen the skill and review its changes.")
            backup = _backup(local, name)
            _move(local, state, target, backup)
        elif revision is None:
            write_json(contained(local, ".hub/lock.json"), state)
        else:
            raise Conflict("The installed skill has already been removed.")
        _audit(local, "UNINSTALL", name, row, "user_request")
        return backup


@dataclass(frozen=True, slots=True, kw_only=True)
class Update:
    name: str
    identifier: str
    status: str
    modified: bool = False
    package: Package | None = None
    revision: str = ""
    review: Review | None = None
    error: str = ""


def _local_hash(target: Path) -> str:
    """Include even dotfiles the user added. Never descend through a link or read a pipe."""
    digest = hashlib.sha256()
    for relative in sorted(p.relative_to(target).as_posix() for p in target.rglob("*")):
        path = contained(target, relative)
        if path.is_file():
            digest.update(relative.encode("utf-8") + b"\0")
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(65536), b""):
                    digest.update(chunk)
        elif not path.is_dir():
            raise ValueError(f"Unexpected file in skill: {relative!r}.")
    return digest.hexdigest()


def _revision(row: Mapping[str, Any], local_hash: str, package: Package) -> str:
    data = json.dumps([row, local_hash, package.revision], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def updates(local: Path, environ: Mapping[str, str], policy: UrlPolicy, *,
            name: str | None = None) -> Generator[Update]:
    """Contact only the registry recorded at install, without holding a filesystem lock.
    Yield one package at a time, so a bulk update need never keep the whole catalog in memory.
    """
    for key, row in installed(local).items():
        if name is not None and key != name:
            continue
        identifier = str(row.get("identifier") or "")
        try:
            target = install_dir(local, row.get("install_path"), key)
            if not contained(target, "SKILL.md").is_file():
                yield Update(name=key, identifier=identifier, status="orphaned")
                continue
            source = str(row.get("source", ""))
            pinned = hub_sources.pinned_identifier(source, identifier)
            package = hub_sources.fetch(hub_sources.optional_skills_dir(environ), pinned, environ,
                                        policy=policy, name=key)
            digest = _local_hash(target)
            recorded = row.get("content_hash")
            modified = "sha256:" + digest[:16] != recorded
            if package.content_hash == recorded:
                yield Update(name=key, identifier=identifier, status="up_to_date", modified=modified)
            else:
                yield Update(name=key, identifier=identifier, status="update_available", modified=modified,
                             revision=_revision(row, digest, package), review=review(package), package=package)
        except (ValueError, OSError, RuntimeError) as error:
            yield Update(name=key, identifier=identifier, status="unavailable", error=str(error))


def update(home: Home, settings: SkillSettings, change: Update, *, overwrite: bool = False) -> Path:
    """An update can opt into replacing local edits. The scan gate remains unconditional."""
    name, package, local = change.name, change.package, settings.local
    if package is None or package.name != name:
        raise Conflict("No update is available for this skill.")
    if change.modified and not overwrite:
        raise Conflict("This skill has local edits. Review the changes before overwriting them.")
    with _locked(home, settings, name) as state:
        previous = state["installed"].get(name)
        if not previous:
            raise Conflict("This skill has already been removed.")
        target = install_dir(local, previous.get("install_path"), name)
        with tempfile.TemporaryDirectory(dir=local / ".hub") as directory:
            staged = Path(directory) / name
            checked = _stage(staged, package)
            checked.check(force=False)
            if change.revision != _revision(previous, _local_hash(target), package):
                raise Conflict("Skill files changed. Check for updates again.")
            row = _row(package, checked, target.relative_to(local).as_posix())
            row["installed_at"] = previous.get("installed_at", row["installed_at"])
            state["installed"][name] = row
            backup = _backup(local, name)
            target.rename(backup)
            try:
                _move(local, state, staged, target)
            except BaseException:
                backup.rename(target)
                raise
        _audit(local, "UPDATE", name, row, package.content_hash)
        return backup
