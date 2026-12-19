"""Skill provenance, curator declarations and reversible library moves."""

import os
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from hermes.core import fs
from hermes.core.home import Home
from hermes.tools.knowledge.skills import (
    ESSENTIAL_SKILLS,
    TIER_LOCAL,
    SkillEntry,
    SkillSettings,
    edits,
    hub,
    load_catalog,
    records,
    sync,
    usage,
    writes,
)
from hermes.tools.knowledge.skills.catalog import read_record
from hermes.tools.knowledge.skills.hub_sources import contained
from hermes.tools.knowledge.skills.manifest import ManifestError


def date(raw: object) -> datetime | None:
    if isinstance(raw, str) and raw:
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def activity(row: Mapping[str, Any]) -> datetime | None:
    fields = ("last_used_at", "last_viewed_at", "last_patched_at", "last_activity_at")
    return max((stamp for field in fields if (stamp := date(row.get(field)))), default=None)


def managed(row: Mapping[str, Any]) -> bool:
    return row.get("created_by") == "agent" or row.get("agent_created") is True


def safe_name(name: str) -> bool:
    return (bool(name) and Path(name).name == name and not name.startswith(".") and "\\" not in name
            and ":" not in name and name == name.strip() and name.isprintable())


def check_tree(source: Path) -> None:
    if source.is_symlink() or not (source / "SKILL.md").is_file() or any(
            p.is_symlink() or (p.name == "SKILL.md" and p.parent != source) for p in source.rglob("*")):
        raise ValueError(f"Cannot move a linked, incomplete or nested skill: {source.name}")


def builtin_names(local: Path) -> set[str]:
    suppressed = contained(local, ".curator_suppressed")
    names = set(sync.read_manifest_file(contained(local, sync.MANIFEST)))
    if suppressed.exists():
        names.update(suppressed.read_text(encoding="utf-8-sig").splitlines())
    return names


def origin(entry: SkillEntry, builtins: set[str], installed: Mapping[str, Mapping[str, Any]]) -> str:
    if entry.root.tier != TIER_LOCAL:
        return "external"
    if entry.name in installed or entry.skill_dir.name in installed or any(
            row.get("install_path") == entry.rel for row in installed.values()):
        return "hub"
    return "bundled" if entry.name in builtins or entry.skill_dir.name in builtins else "agent"


def archive_paths(local: Path) -> Iterator[tuple[str, Path]]:
    archive = contained(local, ".archive")
    for path in sorted(archive.rglob("SKILL.md")):
        if path.is_symlink() or path.parent == archive or not path.is_file():
            continue
        record = read_record(contained(archive, path.relative_to(archive).as_posix()), path.stat())
        if not isinstance(record, ManifestError) and safe_name(record.name):
            yield record.name, path.parent


def require_candidate(settings: SkillSettings, entry: SkillEntry) -> None:
    """Standalone curator hard rules. Recheck even for names supplied outside the candidate list."""
    contained(settings.home, "skills/.usage.json")
    stats = records._read_usage(settings.local)
    names = {entry.name, entry.skill_dir.name}
    kind = origin(entry, builtin_names(settings.local), hub.installed(settings.local))
    row = stats.get(entry.name)
    if (kind != "agent" or not isinstance(row, dict) or not managed(row) or names & ESSENTIAL_SKILLS
            or entry.is_disabled(settings.disabled_for("curator"))):
        raise ValueError(f"Skill '{entry.name}' is outside this review.")
    for name in names:
        current = stats.get(name, {})
        if not isinstance(current, dict) or current.get("pinned") or current.get("locked"):
            raise ValueError(f"Skill '{entry.name}' is protected.")
    check_tree(contained(settings.local, entry.rel))


def rows(settings: SkillSettings, *, platform: str | None = None) -> list[dict[str, Any]]:
    local = settings.local
    contained(local, ".usage.json")
    stats = records._read_usage(local)
    installed, builtins = hub.installed(local), builtin_names(local)
    result = {}
    disabled = settings.disabled_for(platform)
    for entry in load_catalog(settings).entries:
        name = entry.name
        if platform and entry.is_disabled(disabled):
            continue
        if name in result:
            continue
        raw = stats.get(name)
        row = usage._empty_record()
        if isinstance(raw, dict):
            row.update(raw)
        directory = stats.get(entry.skill_dir.name)
        if isinstance(directory, dict) and directory.get("locked"):
            row["locked"] = True
        latest = activity(row)
        count = sum(usage._count(row.get(key)) for key in ("use_count", "view_count", "patch_count"))
        result[name] = {**row, "name": name, "_persisted": isinstance(raw, dict), "activity_count": count,
                        "provenance": origin(entry, builtins, installed),
                        "last_activity_at": latest.isoformat() if latest else None}
    return list(result.values())


def latest_activity(record: Mapping[str, object]) -> str | None:
    """The newest use, view or patch stamp as written (`created_at` left out, so a skill never used stays
    "never")."""
    stamps = [(stamp, str(record[field])) for field in ("last_used_at", "last_viewed_at", "last_patched_at")
              if (stamp := date(record.get(field)))]
    return max(stamps, key=lambda pair: pair[0])[1] if stamps else None


def _total(value: object) -> int:
    """A counter as written: a number or numeric text counts, anything else is 0."""
    if not isinstance(value, (int, float, str)):
        return 0
    try:
        return int(value or 0)
    except (ValueError, OverflowError):
        return 0


@dataclass(frozen=True, slots=True)
class SkillRow:
    """One skill's `.usage.json` record with every missing field at its default (`main`'s `_report_row`)."""

    name: str
    record: Mapping[str, object]  # backfilled, in the order written then the defaults' order
    provenance: str               # agent | bundled | hub | external | plugin
    persisted: bool               # a record exists (a backfilled one does not)
    has_provenance_key: bool      # the written record has a `created_by` key (any value)

    @property
    def use_count(self) -> int:
        return _total(self.record.get("use_count"))

    @property
    def view_count(self) -> int:
        return _total(self.record.get("view_count"))

    @property
    def patch_count(self) -> int:
        return _total(self.record.get("patch_count"))

    @property
    def activity_count(self) -> int:
        """Use, view and patch events together."""
        return self.use_count + self.view_count + self.patch_count

    @property
    def last_activity_at(self) -> str | None:
        return latest_activity(self.record)

    @property
    def created_at(self) -> str | None:
        value = self.record.get("created_at")
        return value if isinstance(value, str) else None

    @property
    def created_by(self) -> object:
        return self.record.get("created_by")

    @property
    def state(self) -> object:
        return self.record.get("state")

    @property
    def pinned(self) -> bool:
        return bool(self.record.get("pinned"))

    def json(self) -> dict[str, object]:
        """The row `hermes curator usage --json` prints: name, the record, provenance, `_persisted`, then the
        newest activity and the activity count."""
        row: dict[str, object] = {"name": self.name, **self.record, "provenance": self.provenance,
                                  "_persisted": self.persisted}
        row.update(last_activity_at=self.last_activity_at, activity_count=self.activity_count)
        return row


@dataclass(frozen=True, slots=True)
class Library:
    """A profile's skills as the curator classifies them for the person (`main`'s tools/skill_usage.py
    reports): who owns each one, which the curator manages, which it could, and one backfilled row each."""

    records: Mapping[str, Mapping[str, object]]  # .usage.json, values that are not objects dropped
    local: Mapping[str, SkillEntry]              # the profile's own skills by name (external and plugin ones not)
    provenance: Mapping[str, str]                # every listed skill: agent | bundled | hub | external | plugin
    bundled: frozenset[str]
    hub: frozenset[str]
    prune_builtins: bool

    @classmethod
    def read(cls, settings: SkillSettings, *, prune_builtins: bool) -> Library:
        """Read once. A damaged `.usage.json` reads as no records, as listings must still answer."""
        local_dir = settings.local
        try:
            stats = records._read_usage(local_dir)
        except ValueError:
            stats = {}
        installed, builtins = hub.installed(local_dir), builtin_names(local_dir)
        own: dict[str, SkillEntry] = {}
        kinds: dict[str, str] = {}
        for entry in load_catalog(settings).entries:
            name = entry.root.qualify(entry.name)
            if name in kinds:
                continue
            kinds[name] = "plugin" if entry.root.plugin else origin(entry, builtins, installed)
            if entry.root.tier == TIER_LOCAL:
                own[name] = entry
        hubbed = {name for name, kind in kinds.items() if kind == "hub"} | set(installed)
        return cls({k: v for k, v in stats.items() if isinstance(v, dict)}, own, kinds, frozenset(builtins),
                   frozenset(hubbed), prune_builtins)

    def agent_created(self, name: str) -> bool:
        """Neither bundled nor from the hub, and not only present in an external directory."""
        return (name not in self.bundled and name not in self.hub
                and (name in self.local or self.provenance.get(name) != "external"))

    def eligible(self, name: str) -> bool:
        """Whether the curator may ever act on *name*: never a hub skill, a bundled one only with
        `curator.prune_builtins`, never one that lives only in an external directory."""
        if name in self.hub:
            return False
        if name in self.bundled:
            return self.prune_builtins
        return name in self.local or self.provenance.get(name) != "external"

    def managed(self, name: str) -> bool:
        return managed(self.records.get(name, {}))

    def row(self, name: str, provenance: str | None = None) -> SkillRow:
        """*name*'s record with every missing field at its default."""
        raw = self.records.get(name)
        fresh = usage._empty_record()
        record = {**raw, **{k: v for k, v in fresh.items() if k not in raw}} if raw is not None else fresh
        return SkillRow(name, record, provenance or self.provenance.get(name, "agent"), raw is not None,
                        raw is not None and "created_by" in raw)

    def curated(self) -> list[SkillRow]:
        """The skills the curator manages: marked ones (and bundled ones under `curator.prune_builtins`), plus a
        pinned local skill it could manage, so a pin never vanishes from the status."""
        names = {name for name in self.local if name not in self.hub
                 and (self.prune_builtins if name in self.bundled else self.managed(name))}
        names.update(name for name, record in self.records.items()
                     if record.get("pinned") and name in self.local and self.eligible(name))
        return [self.row(name) for name in sorted(names)]

    def unmanaged(self) -> list[SkillRow]:
        """Local skills the curator could manage but has no marker for (older records, or made by hand)."""
        return [self.row(name) for name in sorted(self.local) if name not in self.hub and name not in self.bundled
                and not self.managed(name) and self.eligible(name)]

    def usage(self) -> list[SkillRow]:
        """One row per skill in the profile's skills directory (bundled and hub ones too) and per enabled plugin
        skill, by name. Skills of `skills.external_dirs` are not the profile's: they are left out."""
        return [self.row(name, kind) for name, kind in sorted(self.provenance.items())
                if name in self.local or kind == "plugin"]


def _record(data: dict[str, Any], name: str) -> dict[str, Any]:
    if name not in data:
        data[name] = usage._empty_record()
    if not isinstance(data[name], dict):
        raise ValueError(f"Invalid usage record for {name}")
    return data[name]


class Changes:
    """A skill move and its sidecar update. Restore the tree if the usage write fails."""

    def __init__(self, settings: SkillSettings, *, ledger: bool) -> None:
        self.settings = settings
        self.ledger = ledger
        self.rollback = ExitStack()
        self.commit = ExitStack()
        self.locks = ExitStack()

    def apply(self, change: Callable[[dict[str, Any]], None]) -> None:
        contained(self.settings.local, ".usage.json")
        with self.locks:
            try:
                usage._update(self.settings.local, change)
            except BaseException:
                self.rollback.close()
                raise
            self.commit.close()

    def _suppress(self, name: str, archived: bool) -> None:
        path = contained(self.settings.local, ".curator_suppressed")
        self.locks.enter_context(fs.FileLock.beside(path))
        prior = path.read_text(encoding="utf-8-sig") if path.exists() else ""
        names = prior.splitlines()
        if (name in names) == archived:
            return
        if path.exists():
            self.rollback.callback(fs.atomic_write, path, prior)
        else:
            self.rollback.callback(path.unlink, missing_ok=True)
        values = [*names, name] if archived else [line for line in names if line != name]
        fs.atomic_write(path, "".join(line + "\n" for line in values))

    def move(self, name: str, source: Path, row: dict[str, Any], *, builtin: bool, archive: bool, actor: str) -> Path:
        """Move *source* into the archive (flat, under the skill's name; a second one gets its folder name and
        the UTC second) or back out of it; return where it went."""
        local, home = self.settings.local, self.settings.home
        check_tree(source)
        target = contained(local, ".archive/" + name if archive else name)
        if target.exists():
            if not archive:
                raise ValueError(f"destination already exists: {target}")
            target = target.with_name(f"{source.name}-{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}")
        target.parent.mkdir(exist_ok=True)
        previous = records.snapshot(home, source) if self.ledger else []
        source.rename(target)
        self.rollback.callback(target.rename, source)
        if builtin:
            self._suppress(name, archive)
        if archive:
            os.utime(target)
            row.update(state="archived", archived_at=datetime.now(UTC).isoformat())
        else:
            row.update(state="active", archived_at=None)
        if self.ledger:
            reason = "inactive" if actor == "curator" else "manual"
            self.commit.callback(records.append_ledger, home, "archive" if archive else "restore", name,
                                 previous, records.snapshot(home, target), {"reason": reason}, actor=actor)
        return target


@contextmanager
def _locked(home: Home, settings: SkillSettings, name: str) -> Generator[edits.Skills]:
    if not safe_name(name):
        raise ValueError("Invalid skill name")
    contained(home.path, "skills/.usage.json")
    skills = edits.Skills(settings, home.root, home.profile.name, scan=False)
    with writes.locked(skills, [name]):
        yield skills


def find(home: Home, settings: SkillSettings, name: str) -> Path | None:
    """The skill folder *name* (declared name, folder name or categorized path, in any skills directory) resolves
    to, as skill_view resolves it."""
    return edits.Skills(settings, home.root, home.profile.name, scan=False).find(name)


def lock(home: Home, settings: SkillSettings, key: str, locked: bool) -> None:
    """Record the skill folder *key* locked or unlocked: the key the agent's write guard resolves to (`main`'s
    `set_locked`). It binds the agent and the curator; the person's own archive and restore ignore it."""
    with _locked(home, settings, key):
        Changes(settings, ledger=False).apply(lambda data: _record(data, key).update(locked=locked))


def change(home: Home, settings: SkillSettings, name: str, action: str, *, ledger: bool,
           prune_builtins: bool) -> Path | None:
    """The person's *action* on skill *name*; for a move, where the skill went. A pin of a name with no local
    skill is recorded as asked (it applies once such a skill exists)."""
    with _locked(home, settings, name) as skills:
        installed, builtins = hub.installed(settings.local), builtin_names(settings.local)
        move = Changes(settings, ledger=ledger)
        moved: list[Path] = []
        if action in ("pin", "unpin") and skills.find(name) is None:
            move.apply(lambda data: _record(data, name).update(pinned=action == "pin"))
            return None
        if action == "restore":
            if name in installed or skills.find(name) is not None:
                raise ValueError(f"Skill already present: {name}")
            matches = [path for key, path in archive_paths(settings.local) if key == name]
            if not matches:
                raise ValueError(f"No archived skill named {name}")
            source = min(matches, key=lambda path: path.name != name)
            builtin = name in builtins
        else:
            path = skills.find(name)
            entry = next((item for item in load_catalog(settings).entries if item.skill_dir == path), None)
            if not entry or entry.root.tier != TIER_LOCAL:
                raise ValueError(f"No local skill named {name}")
            source = contained(settings.local, entry.rel)
            kind = origin(entry, builtins, installed)
            builtin = kind == "bundled"
            if kind == "hub" or entry.name in ESSENTIAL_SKILLS or (builtin and action != "archive"):
                raise ValueError(f"Skill belongs to its upstream source: {name}")
            name = entry.name
            if not safe_name(name):
                raise ValueError("Invalid skill manifest name")
        if action in ("restore", "archive") and builtin and not prune_builtins:
            raise ValueError(f"Bundled skill pruning is disabled: {name}")

        def apply(data: dict[str, Any]) -> None:
            match action:
                case "pin" | "unpin":
                    _record(data, name)["pinned"] = action == "pin"
                case "adopt":
                    _record(data, name)["created_by"] = "agent"
                case "archive" | "restore":
                    row = _record(data, name)
                    if action == "archive" and row.get("pinned"):
                        raise ValueError(f"{name} is pinned")
                    moved.append(move.move(name, source, row, builtin=builtin, archive=action == "archive",
                                           actor="user"))
                case _:
                    raise ValueError("Unknown skill operation")
        move.apply(apply)
        return moved[0] if moved else None
