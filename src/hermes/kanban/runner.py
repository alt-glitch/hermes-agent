"""Share one board dispatch path between a CLI pass and the gateway's launch profile."""

import asyncio
import logging
import sqlite3
import time
from collections import Counter
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import psutil

from hermes.core.config.store import Config, ConfigStore, Unreadable
from hermes.core.config.views import KanbanSection
from hermes.core.estop import Estop, Gate
from hermes.core.fs import FileLock, LockTimeout
from hermes.core.home import Home, ProfileId
from hermes.core.owner import Background
from hermes.core.profiles.ownership import marker
from hermes.core.units import epoch_seconds
from hermes.kanban.boards import Boards
from hermes.kanban.dispatcher import Allow, Cap, Caps, Dispatcher, TickResult, claimer, dispatch_lock
from hermes.kanban.launch import Launch, Local
from hermes.kanban.triage import Ask, Triage
from hermes.store import StoreError
from hermes.store.kanban import Reconciled, TaskStatus, open_board
from hermes.store.kanban_writes import BoardWriter

log = logging.getLogger(__name__)
_ERRORS = (OSError, ValueError, sqlite3.Error, StoreError, Unreadable)


def _profiles(config: Config) -> frozenset[str] | None:
    """An omitted allowlist means all live profiles. Explicitly empty or malformed means none."""
    raw = config.user.get("kanban", {})
    if not isinstance(raw, Mapping):
        return frozenset()
    names = config.view(KanbanSection).dispatch_profiles
    if "dispatch_profiles" not in raw and names is None:
        return None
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


def profile_summary(config: Config) -> str:
    allowed = _profiles(config)
    if allowed is None:
        return "any"
    if allowed:
        return ", ".join(sorted(allowed))
    return (
        "none (fail-closed: kanban.dispatch_profiles is present but names no valid "
        "profile, or the config could not be read — omit the key to allow any)"
    )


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


def _others(boards: Boards, current: Path, seen: Reconciled) -> int:
    count = 0
    for board in boards.listed(include_archived=False):
        path = boards.database(board.slug, explicit=True)
        if path.is_file() and not path.samefile(current):
            with closing(open_board(path, reconciled=seen)) as store:
                count += len(store.tasks(status=TaskStatus.RUNNING))
    return count


class Runner:
    def __init__(self, home: Home, environ: Mapping[str, str], *, ask: Ask | None = None) -> None:
        self.ask = ask
        self.reapers = Background("kanban reaper")
        self.home = home
        self.boards = Boards.at(home.root, environ)
        self.gate = Gate(Estop.of(home), "kanban", log)
        self.stalled = 0
        self.last_warning = 0
        self.reconciled = Reconciled()  # a board's schema is checked on its first tick, not on every one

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
        if marker(self.home):
            return TickResult(paused=True)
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
                with (
                    FileLock(dispatch_lock(path), timeout=0),
                    closing(open_board(path, reconciled=self.reconciled)) as store,
                ):
                    writer = BoardWriter(store.db)
                    failures = _positive(limit) or _positive(settings.failure_limit) or 2
                    spawner = Launch(
                        self.home, boards, boards.board(slug), writer, settings, explicit, failures,
                        self.reapers,
                    )
                    tick = Dispatcher(
                        store, writer, Local(), spawner, claimer(), failure_limit=failures, pause=self.gate
                    )
                    cap, pressure = _pressure()
                    maximum = maximum if maximum is not None else _positive(settings.unknown.get("max_spawn"))
                    if pressure is not None:
                        allowed = len(store.tasks(status=TaskStatus.RUNNING)) + (1 if pressure == "elevated" else 0)
                        maximum = min(allowed, maximum) if maximum is not None else allowed
                    store_home = self.home.store
                    installed = {
                        p.name for p in (ProfileId.DEFAULT, *store_home.profiles())
                        if marker(store_home.home(p)) is None
                    }
                    try:
                        cooldown = int(boards.environ.get("HERMES_KANBAN_RATE_LIMIT_COOLDOWN_SECONDS", "300"))
                    except ValueError:
                        cooldown = 300
                    caps = Caps(
                        cooldown=cooldown,
                        in_progress=Cap(_positive(settings.max_in_progress) or cap),
                        per_profile=Cap(_positive(settings.max_in_progress_per_profile)),
                        spawns=Cap(maximum),
                        profiles=Allow(_profiles(config)),
                        installed=Allow(frozenset(installed)),
                        default_assignee=settings.default_assignee.strip().lower() or None,
                        review=settings.review_dispatch,
                        stale_seconds=settings.dispatch_stale_timeout_seconds,
                        reconcile_orphans=settings.reconcile_orphans,
                        other_running=_others(boards, path, self.reconciled),
                    )
                    result = tick.tick(epoch_seconds(time.time()), caps, dry_run=dry_run)
                    result.memory_pressure = pressure
                    if not result.spawned and not result.paused:
                        result.ready_pending = bool(result.skipped_unassigned) or any(
                            task.assignee in installed
                            and caps.profiles.admits(task.assignee)
                            and not task.claim_lock
                            for task in store.tasks(status=TaskStatus.READY)
                        )
                    return result
            except LockTimeout:
                return TickResult(skipped_locked=True)

    def warning(self, results: list[TickResult], now: int) -> str | None:
        """Report six consecutive unsuccessful ticks, rate limited to once per five minutes."""
        pending = any(r.ready_pending for r in results) and not any(r.spawned for r in results)
        self.stalled = self.stalled + 1 if pending else 0
        if self.stalled < 6 or now - self.last_warning < 300:
            return None
        self.last_warning = now
        reasons = Counter(reason for r in results for _, reason in r.guarded)
        for result in results:
            if result.rate_limited:
                reasons["rate_limited"] += len(result.rate_limited)
            if result.skipped_locked:
                reasons["skipped_locked"] += 1
        constraints = [f"{key}={count}" for key, count in sorted(reasons.items())]
        pressure = next((r.memory_pressure for r in results if r.memory_pressure), None)
        if pressure:
            constraints.append(f"memory_pressure={pressure}")
        held = f" Last tick held back: {', '.join(constraints)}." if constraints else ""
        return (
            f"dispatcher stuck: ready queue non-empty for {self.stalled} consecutive ticks but 0 workers spawned "
            f"successfully.{held} Check profile health (venv, PATH, credentials) and `hermes kanban list "
            "--status ready` / `hermes kanban list --status blocked` for recent spawn_failed tasks."
        )

    def gateway_tick(self) -> int:
        if marker(self.home):
            return 1
        config = self.config()
        section = config.view(KanbanSection)
        results = []
        if section.dispatch_in_gateway:
            budget = max(1, section.auto_decompose_per_tick or 3) if section.auto_decompose else 0
            for board in self.boards.listed(include_archived=False):
                if not self.boards.database(board.slug, explicit=True).is_file():
                    continue
                if self.ask and budget > 0 and not self.gate.held():
                    try:
                        planner = Triage(self.home, self.boards, board.slug, self.ask)
                        for key in planner.candidates(limit=budget):
                            if self.gate.held():
                                break
                            budget -= 1
                            outcome = planner.run(key, decompose=True, author="auto-decomposer")
                            if not outcome.ok:
                                log.warning("Kanban %s triage %s: %s", board.slug, key, outcome.reason)
                    except _ERRORS:
                        log.exception("kanban triage unavailable for %s", board.slug)
                try:
                    result = self.once(config, board.slug, existing=True)
                    results.append(result)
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
        if message := self.warning(results, int(time.time())):
            log.warning("kanban %s", message)
        return max(section.dispatch_interval_seconds, 1)


async def serve(home: Home, environ: Mapping[str, str], *, ask: Ask) -> None:
    """One loop for the root. Each tick reloads dispatch policy before looking for work."""
    runner = Runner(home, environ, ask=ask)
    while True:
        try:
            interval = await asyncio.to_thread(runner.gateway_tick)
        except _ERRORS:
            log.exception("kanban dispatch unavailable")
            interval = 60
        await asyncio.sleep(interval)
