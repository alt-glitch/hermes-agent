"""Share one board dispatch path between a CLI pass and the gateway's launch profile."""

import asyncio
import logging
import sqlite3
import time
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import psutil

from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.config.views import KanbanSection
from hermes.core.estop import Estop, Gate
from hermes.core.fs import FileLock, LockTimeout
from hermes.core.home import Home, ProfileId
from hermes.core.units import epoch_seconds
from hermes.kanban.boards import Boards
from hermes.kanban.dispatcher import Cap, Caps, Dispatcher, TickResult, claimer, dispatch_lock
from hermes.kanban.launch import Launch, Local
from hermes.store import StoreError
from hermes.store.kanban import TaskStatus, open_board
from hermes.store.kanban_writes import BoardWriter

log = logging.getLogger(__name__)
_ERRORS = (OSError, ValueError, sqlite3.Error, StoreError, Unreadable)


def _profiles(config: Config) -> frozenset[str] | None:
    """An omitted allowlist means all live profiles. Explicitly empty or malformed means none."""
    raw = config.user.get("kanban", {})
    if not isinstance(raw, Mapping):
        return frozenset()
    if "dispatch_profiles" not in raw and config.get("kanban.dispatch_profiles") is None:
        return None
    names = config.get("kanban.dispatch_profiles")
    if isinstance(names, str):
        names = [part for part in names.split(",") if part.strip()]
    if not isinstance(names, (list, tuple)):
        return frozenset()
    allowed = set()
    for name in names:
        try:
            allowed.add(ProfileId.parse(name).name)
        except ValueError:
            continue
    return frozenset(allowed)


def _positive(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _pressure() -> tuple[int, str | None]:
    try:
        memory = psutil.virtual_memory()
    except OSError, NotImplementedError:
        return 2, None
    cap = min(8, max(2, memory.total // (512 * 1024**2)))
    if memory.available < max(64 * 1024**2, memory.total * 0.05):
        return cap, "critical"
    if memory.available < max(128 * 1024**2, memory.total * 0.15):
        return cap, "elevated"
    return cap, None


def _others(boards: Boards, current: Path) -> int:
    count = 0
    for board in boards.listed(include_archived=False):
        path = boards.database(board.slug, explicit=True)
        if path.is_file() and not path.samefile(current):
            with closing(open_board(path)) as store:
                count += len(store.tasks(status=TaskStatus.RUNNING))
    return count


class Runner:
    def __init__(self, home: Home, environ: Mapping[str, str]) -> None:
        self.home = home
        self.boards = Boards.at(home.root, environ)
        self.gate = Gate(Estop.of(home), "kanban", log)

    def config(self) -> Config:
        return ConfigStore(self.home.path).load(lookup=self.boards.environ.get)

    def once(
        self,
        config: Config,
        board: str | None = None,
        *,
        maximum: int | None = None,
        limit: int | None = None,
        dry_run: bool = False,
        existing: bool = False,
    ) -> TickResult:
        settings = config.view(KanbanSection)
        boards = self.boards
        explicit = board is not None
        with boards.lock():
            slug = boards.resolve(board)
            path = boards.database(slug, explicit=explicit)
            if existing and not path.is_file():
                return TickResult()
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with FileLock(dispatch_lock(path), timeout=0), closing(open_board(path)) as store:
                    writer = BoardWriter(store.db)
                    failures = _positive(limit) or _positive(settings.failure_limit) or 2
                    spawner = Launch(self.home, boards, boards.board(slug), writer, settings, explicit, failures)
                    tick = Dispatcher(
                        store, writer, Local(), spawner, claimer(), failure_limit=failures, pause=self.gate
                    )
                    cap, pressure = _pressure()
                    maximum = maximum if maximum is not None else _positive(config.get("kanban.max_spawn"))
                    if pressure is not None:
                        allowed = len(store.tasks(status=TaskStatus.RUNNING)) + (1 if pressure == "elevated" else 0)
                        maximum = min(allowed, maximum) if maximum is not None else allowed
                    installed = {"default", *(p.name for p in self.home.store.profiles())}
                    try:
                        cooldown = int(boards.environ.get("HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS", "300"))
                    except ValueError:
                        cooldown = 300
                    caps = Caps(
                        cooldown=cooldown,
                        in_progress=Cap(_positive(settings.max_in_progress) or cap),
                        per_profile=Cap(_positive(settings.max_in_progress_per_profile)),
                        spawns=Cap(maximum),
                        profiles=_profiles(config),
                        installed=frozenset(installed),
                        default_assignee=settings.default_assignee.strip().lower() or None,
                        review=settings.review_dispatch,
                        stale_seconds=settings.dispatch_stale_timeout_seconds,
                        reconcile_orphans=settings.reconcile_orphans,
                        other_running=_others(boards, path),
                    )
                    result = tick.tick(epoch_seconds(time.time()), caps, dry_run=dry_run)
                    result.memory_pressure = pressure
                    return result
            except LockTimeout:
                return TickResult(skipped_locked=True)

    def gateway_tick(self) -> int:
        config = self.config()
        section = config.view(KanbanSection)
        if section.dispatch_in_gateway:
            for board in self.boards.listed(include_archived=False):
                if not self.boards.database(board.slug, explicit=True).is_file():
                    continue
                try:
                    result = self.once(config, board.slug, existing=True)
                    if result.spawned or result.reclaimed or result.spawn_failed:
                        log.info(
                            "kanban %s started %d, reclaimed %d, failed to start %d",
                            board.slug,
                            len(result.spawned),
                            len(result.reclaimed),
                            len(result.spawn_failed),
                        )
                except _ERRORS:
                    log.exception("kanban dispatch failed for %s", board.slug)
        return max(section.dispatch_interval_seconds, 1)


async def serve(home: Home, environ: Mapping[str, str]) -> None:
    """One loop for the root. Each tick reloads dispatch policy before looking for work."""
    runner = Runner(home, environ)
    while True:
        try:
            interval = await asyncio.to_thread(runner.gateway_tick)
        except _ERRORS:
            log.exception("kanban dispatch unavailable")
            interval = 60
        await asyncio.sleep(interval)
