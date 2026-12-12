"""Reconnect optional skills copied before Hub ownership tracking, with an explicit restore path."""

import shutil
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from hermes.core.fs import write_json
from hermes.core.home import Home
from hermes.tools.knowledge.skills import hub, hub_sources, sync
from hermes.tools.knowledge.skills.catalog import iter_skill_files
from hermes.tools.knowledge.skills.hub_sources import Offer, contained, install_dir
from hermes.tools.knowledge.skills.manifest import skill_name_of
from hermes.tools.knowledge.skills.settings import SkillSettings


@dataclass(frozen=True, slots=True)
class Repair:
    name: str
    status: str
    backups: tuple[Path, ...] = ()


def _matching(local: Path, offer: Offer, name: str) -> list[Path]:
    matches = []
    for md in iter_skill_files(local, follow=False):
        if md.is_symlink() or md.parent == local:
            continue
        candidate = contained(local, md.parent.relative_to(local).as_posix())
        if candidate.name == name or skill_name_of(md, candidate.name) in (name, offer.name):
            matches.append(candidate)
    return matches


def _same(active: Path, source: Path) -> bool:
    """Runtime caches are disposable. A user dotfile or independent script is an edit."""
    files = sync.package_files(source)
    return (active.is_dir() and sync.package_files(active) == files
            and all(contained(active, file).read_bytes() == contained(source, file).read_bytes() for file in files))


def _repair(home: Home, settings: SkillSettings, root: Path, offer: Offer, restore: bool) -> Repair:
    local = settings.local
    relative = offer.identifier.removeprefix("official/")
    source = contained(root, relative)
    name = source.name
    with hub._locked(home, settings, name) as state:
        installed = state["installed"]
        previous = installed.get(name)
        if previous and (not restore or previous.get("source") != "official"):
            return Repair(name, "tracked")
        target = install_dir(local, relative, name)
        matches = _matching(local, offer, name) if restore or not target.exists() else [target]
        if not restore and not target.exists():
            candidates = [d for d in matches if d.name == name]
            if len(candidates) != 1:
                return Repair(name, "skipped")
            target = candidates[0]
        changed = not _same(target, source)
        if changed and not restore:
            return Repair(name, "skipped")
        owners = {row.get("install_path") for other, row in installed.items() if other != name}
        retire = [p for p in matches if p != target] if restore else []
        if changed and target.exists():
            retire.append(target)
        if any(p.relative_to(local).as_posix() in owners for p in [target, *retire]):
            raise hub.Conflict(f"Another Hub package owns a matching copy of {name!r}.")
        if any(p != target and (target in p.parents or p in target.parents) for p in retire):
            raise hub.Conflict("A matching copy contains another skill.")
        moved = []
        with tempfile.TemporaryDirectory(dir=local / ".hub") as directory:
            staged = Path(directory) / name
            if changed:
                # Validate the whole source before copying. Never dereference a link in a package.
                for member in source.rglob("*"):
                    contained(source, member.relative_to(source).as_posix())
                shutil.copytree(source, staged, ignore=sync._skip_caches)
                target.parent.mkdir(parents=True, exist_ok=True)
            package = staged if changed else target
            now = datetime.now(UTC).isoformat()
            row = {"identifier": offer.identifier, "source": "official", "trust_level": offer.trust,
                   "scan_verdict": "backfilled", "files": sync.package_files(package),
                   "metadata": {"backfilled_from": "optional-skills"}, "updated_at": now,
                   "install_path": target.relative_to(local).as_posix(),
                   "installed_at": previous.get("installed_at", now) if previous else now,
                   "content_hash": "sha256:" + hub._local_hash(package)[:16]}
            installed[name] = row
            try:
                for old in retire:
                    backup = hub._backup(local, old.name)
                    old.rename(backup)
                    moved.append((old, backup))
                if changed:
                    hub._move(local, state, staged, target)
                else:
                    write_json(contained(local, ".hub/lock.json"), state)
            except BaseException:
                for old, backup in reversed(moved):
                    backup.rename(old)
                raise
        hub._audit(local, "RESTORE" if changed else "BACKFILL", name, row, str(row["content_hash"]))
        return Repair(name, "restored" if changed else "backfilled", tuple(backup for _, backup in moved))


def repair(home: Home, settings: SkillSettings, name: str, *, restore: bool) -> list[Repair]:
    root = hub_sources.optional_skills_dir(settings.environ)
    offers = [entry for entry in hub_sources.catalog(root)
              if name in ("all", "*", entry.name, entry.identifier, entry.identifier.rsplit("/", 1)[-1])]
    if not offers:
        raise ValueError(f"Official optional skill not found: {name}")
    if len(offers) > 1 and name not in ("all", "*"):
        raise ValueError("Several skills match. Supply the full official identifier.")
    return [_repair(home, settings, root, entry, restore) for entry in offers]
