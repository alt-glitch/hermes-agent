"""Deterministic skill curation using the same locks as edits, telemetry and explicit installs."""

import json
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from hermes.core import fs
from hermes.core.config.store import Config
from hermes.core.config.views import CuratorSection
from hermes.core.home import Home
from hermes.tools.knowledge.skills import (
    ESSENTIAL_SKILLS,
    TIER_LOCAL,
    SkillEntry,
    SkillSettings,
    edits,
    hub,
    load_catalog,
    manage,
    records,
    sync,
    usage,
)
from hermes.tools.knowledge.skills.hub_sources import contained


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


def _date(raw: object) -> datetime | None:
    if isinstance(raw, str) and raw:
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def due(options: CuratorSection, data: Mapping[str, Any], now: datetime) -> bool:
    if not options.enabled or data.get("paused"):
        return False
    last = _date(data.get("last_run_at"))
    return last is None or now - last >= timedelta(hours=max(options.interval_hours, 1))


def _archive(settings: SkillSettings, entry: SkillEntry, record: dict[str, Any], *, builtin: bool,
             ledger: bool, now: datetime) -> None:
    local, name = settings.local, entry.name
    source = contained(local, entry.rel)
    target = contained(local, ".archive/" + name)
    if target.exists():
        target = target.with_name(f"{name}-{time.time_ns()}")
    target.parent.mkdir(exist_ok=True)
    previous = records.snapshot(settings.home, source) if ledger else []
    source.rename(target)
    try:
        if builtin:
            path = contained(local, ".curator_suppressed")
            with fs.FileLock.beside(path):
                prior = path.read_text(encoding="utf-8-sig") if path.exists() else ""
                if name not in prior.splitlines():
                    fs.atomic_write(path, prior.rstrip() + "\n" + name + "\n")
    except OSError:
        target.rename(source)
        raise
    record.update(state="archived", archived_at=now.isoformat())
    if ledger:
        records.append_ledger(settings.home, "archive", name, previous, records.snapshot(settings.home, target),
                              {"reason": "inactive"}, actor="curator")


def _transition(settings: SkillSettings, entry: SkillEntry, options: CuratorSection, data: dict[str, Any], *,
                builtin: bool, ledger: bool, now: datetime, counts: dict[str, int]) -> None:
    name = entry.name
    row = data.get(name)
    if not isinstance(row, dict):
        if not builtin:
            return
        row = data[name] = usage._empty_record()
    if not (builtin or row.get("created_by") == "agent" or row.get("agent_created") is True):
        return
    counts["checked"] += 1
    if row.get("pinned") or row.get("locked") or row.get("state") == "archived":
        return
    by_directory = data.get(entry.skill_dir.name)
    if isinstance(by_directory, dict) and by_directory.get("locked"):
        return
    fields = ("last_used_at", "last_viewed_at", "last_patched_at", "last_activity_at", "first_seen_at")
    anchor = max((date for key in fields if (date := _date(row.get(key)))), default=None)
    if builtin and not anchor and not row.get("use_count"):
        row.update(first_seen_at=now.isoformat(), created_at=now.isoformat())
        counts["seeded"] += 1
        return
    age = now - (anchor or _date(row.get("created_at")) or now)
    stale = age >= timedelta(days=max(1, options.stale_after_days))
    if age >= timedelta(days=max(1, options.archive_after_days)) and (stale or row.get("use_count")):
        _archive(settings, entry, row, builtin=builtin, ledger=ledger, now=now)
        counts["archived"] += 1
    elif stale and row.get("state", "active") == "active":
        row["state"] = "stale"
        counts["stale"] += 1
    elif not stale and row.get("state") == "stale":
        row["state"] = "active"
        counts["reactivated"] += 1


def review(home: Home, config: Config, environ: Mapping[str, str], protected: set[str], *,
           scheduled: bool = False) -> None:
    options = config.view(CuratorSection)
    if not options.enabled:
        raise ValueError("The skill curator is disabled.")
    settings = SkillSettings.parse(home, config, environ)
    before = time.monotonic()
    now = datetime.now(UTC)
    counts = dict.fromkeys(("checked", "seeded", "stale", "archived", "reactivated"), 0)
    path = contained(home.path, "skills/.curator_state")
    path.parent.mkdir(parents=True, exist_ok=True)
    with fs.FileLock.beside(path):
        state_data = _read(path)
        if scheduled and not due(options, state_data, now):
            return
        skills = edits.Skills(settings, home.root, home.profile.name, scan=False)
        manifest = sync.read_manifest_file(settings.local / sync.MANIFEST)
        blocked = protected | ESSENTIAL_SKILLS
        ledger = records.ledger_on(config)
        for entry in load_catalog(settings).entries:
            name = entry.name
            if (entry.root.tier != TIER_LOCAL or not name or Path(name).name != name or name.startswith(".")
                    or name in blocked or entry.rel in blocked or entry.skill_dir.name in blocked
                    or entry.skill_dir.is_symlink() or entry.path.is_symlink()):
                continue
            builtin = name in manifest
            if builtin and not options.prune_builtins:
                continue
            with manage._locked(skills, [name]):
                if skills.find(name) != entry.skill_dir or any(p.is_symlink() for p in entry.skill_dir.rglob("*")):
                    continue
                if any(row.get("install_path") == entry.rel for row in hub.installed(settings.local).values()):
                    continue
                usage._update(settings.local, lambda data, item=entry, bundled=builtin:
                              _transition(settings, item, options, data, builtin=bundled, ledger=ledger,
                                          now=now, counts=counts))
        summary = ", ".join(f"{value} {key}" for key, value in counts.items())
        state_data.update(last_run_at=now.isoformat(), last_run_summary=summary,
                          last_run_duration_seconds=time.monotonic() - before,
                          run_count=usage._count(state_data.get("run_count")) + 1)
        fs.atomic_write(path, json.dumps(state_data, indent=2, sort_keys=True))
