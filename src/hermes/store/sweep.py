"""Opt-in history maintenance, coordinated by the profile database across CLI, cron and gateway."""

import contextlib
import json
import logging
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import dataclass
from functools import partial

from hermes.core import fs, liveness
from hermes.core.config.retention import Choice, choice
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import SessionsSection
from hermes.core.home import Home
from hermes.core.ids import SessionId
from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.scalars import parse_float
from hermes.core.units import Seconds
from hermes.store import holders, lineage, retention, retirement
from hermes.store.db import StoreError
from hermes.store.maintenance import StoreFile
from hermes.store.session_dump import SessionMatch
from hermes.store.sessions import SessionStore, open_state

log = logging.getLogger(__name__)
_DAY = 86400
_EMPTY = ("cron", "kanban", "subagent", "tool", "recovered")
_ORPHANS = (*_EMPTY, "cli", "oneshot", "acp", "api_server")


@dataclass(frozen=True, slots=True)
class Sweep:
    deleted: tuple[SessionId, ...] = ()
    closed: int = 0
    archived: int = 0
    vacuumed: bool = False


def _due(conn: sqlite3.Connection, key: str, now: float, interval: Seconds) -> bool:
    row = conn.execute("SELECT value FROM state_meta WHERE key = ?", (key,)).fetchone()
    return row is None or now - parse_float(row[0], 0) >= interval


def _stamp(conn: sqlite3.Connection, key: str, now: float) -> None:
    conn.execute("INSERT INTO state_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, str(now)))


def _orphans(conn: sqlite3.Connection, now: float, days: int) -> tuple[list[SessionId], list[SessionId]]:
    """Empty fire-and-forget jobs have nothing to resume. Other stale jobs get a fresh retention window."""
    rows = conn.execute(f"""
        SELECT s.id, s.source, s.started_at, {lineage.freshest('s')} AS active,
               s.title IS NULL AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.session_id=s.id)
        FROM sessions s WHERE s.ended_at IS NULL AND s.pinned=0 AND s.archived=0
          AND s.source IN (SELECT value FROM json_each(?))
          AND NOT EXISTS (SELECT 1 FROM sessions child WHERE child.parent_session_id=s.id)
          AND s.parent_session_id IS NULL""", (json.dumps(_ORPHANS),))
    empty, close = [], []
    for key, source, start, active, untitled_empty in rows:
        if active is None:
            continue
        if (source in _EMPTY and untitled_empty and isinstance(start, (int, float))
                and max(start, active) < now - _DAY):
            empty.append(SessionId(key))
        elif active < now - days * _DAY:
            close.append(SessionId(key))
    return empty, close


def _sweep(conn: sqlite3.Connection, owner: ProfileOwner, policy: Choice, now: float) -> Sweep:
    settings = policy.settings
    interval = Seconds(settings.min_interval_hours * 3600)
    busy = partial(holders.busy, owner.path)
    removed: tuple[SessionId, ...] = ()
    closed = archived = 0
    if settings.auto_archive and policy.archive_days is not None and _due(conn, "last_auto_archive", now, interval):
        match = SessionMatch(last_active_before=now - policy.archive_days * _DAY)
        targets = retention.eligible(conn, match, retention.Archive(include_open=True, idle=True))
        idle = retention.available(conn, targets, now, busy)
        if idle:
            archived = conn.execute("""
                UPDATE sessions SET archived=1, auto_archived=1 WHERE archived=0
                AND id IN (SELECT value FROM json_each(?))""", (json.dumps(idle),)).rowcount
        _stamp(conn, "last_auto_archive", now)
    if settings.auto_prune and _due(conn, "last_auto_prune", now, interval):
        cutoff = now - settings.retention_days * _DAY
        match = SessionMatch(last_active_before=cutoff)
        ended = retention.eligible(conn, match, retention.Prune(include_archived=True))
        empty, stale = _orphans(conn, now, settings.retention_days)
        removed = retention.available(conn, (*ended, *empty), now, busy, pruning=True)
        if removed:
            retirement.delete(conn, removed, now, sweep=True)
        closing = retention.available(conn, tuple(stale), now, busy, pruning=True)
        if closing:
            closed = conn.execute("""
                UPDATE sessions SET ended_at=?, end_reason='startup_orphan_reap', last_activity_at=?
                WHERE id IN (SELECT value FROM json_each(?))""", (now, now, json.dumps(closing))).rowcount
        _stamp(conn, "last_auto_prune", now)
    return Sweep(removed, closed, archived)


def _vacuum(conn: sqlite3.Connection, target: StoreFile, settings: SessionsSection, now: float) -> bool:
    if not _due(conn, "last_vacuum", now, Seconds(settings.min_vacuum_interval_days * _DAY)):
        return False
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    free = conn.execute("PRAGMA freelist_count").fetchone()[0]
    if free * 4 <= pages or holders.refusal(target.path, "optimize"):
        return False
    target.check(target.path)
    conn.execute("VACUUM")
    _stamp(conn, "last_vacuum", now)
    return True


def run_due(home: Home, environ: Mapping[str, str], *, now: float | None = None,
            owner: ProfileOwner | None = None) -> Sweep:
    """Do not initialize an unused profile or grant deletion because a settings read failed."""
    if environ.get("HERMES_IGNORE_USER_CONFIG") == "1":
        return Sweep()
    path = home.path / "state.db"
    if not path.is_file() or path.is_symlink():
        return Sweep()
    owner = owner or ProfileOwner.bind(home.path)
    if owner.path != home.path:
        return Sweep()
    try:
        owner.check()
        settings = choice(home.path, environ).settings
        if not (settings.auto_prune or settings.auto_archive):
            return Sweep()
        target = StoreFile.bind(home.path)
        store = ConfigStore(home.path)
        # The same lock order as ConfigStore.update when it moves a secret into .env.
        with (fs.FileLock.beside(store.config_path, timeout=0),
              fs.FileLock.beside(store.env_path, timeout=0)):
            owner.check()
            target.check(path)
            if liveness.changing(home):
                return Sweep()
            current = choice(home.path, environ)
            current.validate()
            settings = current.settings
            if not (settings.auto_prune or settings.auto_archive):
                return Sweep()
            stamp = time.time() if now is None else now

            def commit(conn: sqlite3.Connection) -> Sweep:
                target.check(path)
                result = _sweep(conn, owner, current, stamp)
                # Managed policy and external editors do not take the profile locks.
                # Reject inside the transaction so receipts and clocks roll back too.
                if liveness.changing(home) or choice(home.path, environ) != current:
                    raise ValueError("Session retention changed during automatic maintenance.")
                target.check(path)
                return result

            with contextlib.closing(open_state(home.path)) as db:
                result = db.write(commit)
                if result.deleted:
                    target.check(db.path)
                    retention.remove_transcripts(owner, SessionStore(db), set(result.deleted))
                    if settings.vacuum_after_prune:
                        try:
                            if db.maintain(lambda c: _vacuum(c, target, settings, stamp)):
                                return Sweep(result.deleted, result.closed, result.archived, True)
                        except (OSError, ValueError, sqlite3.Error):
                            log.warning("History was pruned but the database could not be compacted.")
                return result
    except fs.LockTimeout:
        return Sweep()
    except (OSError, Unreadable, StoreError, ValueError, sqlite3.Error):
        log.warning("Could not complete automatic session maintenance for this profile.")
        return Sweep()
