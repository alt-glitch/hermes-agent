"""Deterministic skill curation using the same locks as edits, telemetry and explicit installs."""

import json
import time
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from hermes.core import fs
from hermes.core.config.store import Config
from hermes.core.config.views import CuratorSection
from hermes.core.home import Home
from hermes.core.profiles.ownership import ProfileOwner
from hermes.tools.knowledge.skills import (
    ESSENTIAL_SKILLS,
    TIER_LOCAL,
    SkillEntry,
    SkillSettings,
    curator_jobs,
    edits,
    hub,
    load_catalog,
    manage,
    records,
    usage,
)
from hermes.tools.knowledge.skills import curator_library as library
from hermes.tools.knowledge.skills.hub_sources import contained


def worker_args(owner: ProfileOwner) -> tuple[str, str, str]:
    """A worker queued before a rename must not curate a new agent with the same name."""
    owner.check()
    assert owner.identity is not None
    return "curator", str(owner.identity[0]), str(owner.identity[1])


def _read(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("Invalid curator state.")
    return data


def state(home: Home, *, paused: bool | None = None) -> dict[str, Any]:
    path = contained(home.path, "skills/.curator_state")
    if paused is None:
        return _read(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with fs.FileLock.beside(path):
        data = _read(path)
        data["paused"] = paused
        fs.atomic_write(path, json.dumps(data, indent=2, sort_keys=True))
        return data


def interval_hours(options: CuratorSection) -> int:
    """`curator.interval_hours`; below 1 it reads as the default (a run on every idle tick otherwise)."""
    return options.interval_hours if options.interval_hours > 0 else 168


def stale_after_days(options: CuratorSection) -> int:
    """`curator.stale_after_days`; below 1 it reads as the default."""
    return options.stale_after_days if options.stale_after_days > 0 else 14


def archive_after_days(options: CuratorSection) -> int:
    """`curator.archive_after_days`; below 1 it reads as the default."""
    return options.archive_after_days if options.archive_after_days > 0 else 30


def _due(options: CuratorSection, data: Mapping[str, Any], now: datetime) -> bool:
    last = library.date(data.get("last_run_at"))
    hours = interval_hours(options)
    return bool(options.enabled and not data.get("paused") and last and now - last >= timedelta(hours=hours))


def due(home: Home, options: CuratorSection, now: datetime, owner: ProfileOwner) -> bool:
    """Start the clock on first observation, so an upgrade cannot archive skills on startup."""
    if not options.enabled:
        return False
    path = contained(home.path, "skills/.curator_state")
    owner.check()
    with fs.FileLock.beside(path):
        owner.check()
        data = _read(path)
        if not data.get("paused") and library.date(data.get("last_run_at")) is None:
            data.update(last_run_at=now.isoformat(), last_run_summary="First review deferred for one interval.")
            fs.atomic_write(path, json.dumps(data, indent=2, sort_keys=True))
            return False
        return _due(options, data, now)


def protected_names(home: Home) -> set[str]:
    """Preview names for the pass. Every live archive rechecks under the jobs lock."""
    cron = curator_jobs.checked_store(home)
    if not cron.path.exists():
        return set()
    return {skill for row in cron.read().records() for skill in curator_jobs.names(row)}


def _transition(data: dict[str, Any], *, entry: SkillEntry, options: CuratorSection, owner: ProfileOwner,
                builtin: bool, now: datetime, counts: dict[str, int], changes: library.Changes | None) -> None:
    owner.check()  # after both the skill lock and the usage sidecar lock
    name = entry.name
    row = data.get(name)
    if not isinstance(row, dict):
        if not builtin:
            return
        row = data[name] = usage._empty_record()
    if not (builtin or library.managed(row)):
        return
    counts["checked"] += 1
    if row.get("pinned") or row.get("locked") or row.get("state") == "archived":
        return
    by_directory = data.get(entry.skill_dir.name)
    if isinstance(by_directory, dict) and by_directory.get("locked"):
        return
    anchor = library.activity(row) or library.date(row.get("first_seen_at"))
    if builtin and not anchor and not row.get("use_count"):
        row.update(first_seen_at=now.isoformat(), created_at=now.isoformat())
        counts["seeded"] += 1
        return
    age = now - (anchor or library.date(row.get("created_at")) or now)
    stale = age >= timedelta(days=stale_after_days(options))
    threshold = archive_after_days(options)
    if age >= timedelta(days=threshold) and (stale or usage._count(row.get("use_count"))):
        if changes:
            changes.move(name, contained(changes.settings.local, entry.rel), row, builtin=builtin,
                         archive=True, actor="curator")
        counts["archived"] += 1
    elif stale and row.get("state", "active") == "active":
        row["state"] = "stale"
        counts["stale"] += 1
    elif not stale and row.get("state") == "stale":
        row["state"] = "active"
        counts["reactivated"] += 1


@dataclass(frozen=True, slots=True)
class Transitions:
    counts: dict[str, int]

    @property
    def summary(self) -> str:
        return ", ".join(f"{value} {key}" for key, value in self.counts.items())


def review(home: Home, config: Config, environ: Mapping[str, str], protected: set[str], *,
           owner: ProfileOwner, scheduled: bool = False, preview: bool = False) -> Transitions | None:
    owner.check()
    options = config.view(CuratorSection)
    if not options.enabled:
        raise ValueError("The skill curator is disabled.")
    settings = SkillSettings.parse(home, config, environ)
    before = time.monotonic()
    now = datetime.now(UTC)
    counts = dict.fromkeys(("checked", "seeded", "stale", "archived", "reactivated"), 0)
    path = contained(home.path, "skills/.curator_state")
    if not preview:
        home.mkdir("skills")
    with nullcontext() if preview else fs.FileLock.beside(path):
        owner.check()
        state_data = _read(path)
        if scheduled and not _due(options, state_data, now):
            return None
        skills = edits.Skills(settings, home.root, home.profile.name, scan=False)
        contained(settings.local, ".usage.json")
        manifest = library.builtin_names(settings.local)
        blocked = protected | ESSENTIAL_SKILLS
        ledger = records.ledger_on(config)
        stats = records._read_usage(settings.local) if preview else {}
        for entry in load_catalog(settings).entries:
            name = entry.name
            if (entry.root.tier != TIER_LOCAL or not library.safe_name(name) or name in blocked
                    or entry.rel in blocked or entry.skill_dir.name in blocked):
                continue
            with nullcontext() if preview else manage._locked(skills, [name]):
                if skills.find(name) != entry.skill_dir:
                    continue
                try:
                    library.check_tree(contained(settings.local, entry.rel))
                except ValueError:
                    continue
                kind = library.origin(entry, manifest, hub.installed(settings.local))
                if kind == "hub" or (kind == "bundled" and not options.prune_builtins):
                    continue
                change = partial(_transition, entry=entry, options=options, owner=owner, builtin=kind == "bundled",
                                 now=now, counts=counts)
                if preview:
                    change(stats, changes=None)
                else:
                    owner.check()
                    with curator_jobs.checked_store(home).editing() as current:
                        owner.check()
                        if curator_jobs.referenced(current, entry):
                            protected.add(name)
                            continue
                        changes = library.Changes(settings, ledger=ledger)
                        changes.apply(partial(change, changes=changes))
        result = Transitions(counts)
        if not preview:
            owner.check()
            state_data.update(last_run_at=now.isoformat(), last_run_summary=result.summary,
                              last_run_duration_seconds=time.monotonic() - before,
                              run_count=usage._count(state_data.get("run_count")) + 1)
            fs.atomic_write(path, json.dumps(state_data, indent=2, sort_keys=True))
        return result


def reviewed(owner: ProfileOwner, summary: str, elapsed: float, report: Path) -> None:
    """A long model review must not undo a concurrent pause or reset the idle clock."""
    owner.check()
    path = contained(owner.path, "skills/.curator_state")
    path.parent.mkdir(exist_ok=True)
    with fs.FileLock.beside(path):
        owner.check()
        current = _read(path)
        current.update(last_run_summary=summary, last_run_duration_seconds=elapsed, last_report_path=str(report))
        fs.atomic_write(path, json.dumps(current, indent=2, sort_keys=True), follow_symlinks=False,
                        before_replace=owner.check)
