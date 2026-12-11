"""The kanban dispatcher as a process: one tick per board of the root, every `kanban.dispatch_interval_seconds`.

`serve` has the shape of `hermes.cron.host.serve` so one supervised process (the gateway, as in `main`)
hosts both on threads of its own; `hermes kanban daemon --force` runs it in the foreground and `hermes
kanban dispatch` runs one pass. Two hosts never dispatch one root at once: `serve` holds the machine-wide
`<root>/kanban/.dispatcher.lock` for its life (`main` dfa561092a) and a pass takes each board's
`kanban.db.dispatch.lock` without waiting (a busy board is skipped this tick). Nothing starts while the
emergency stop is held; workers already running keep their claims.
"""

import logging
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from hermes.core import fs
from hermes.core.estop import Estop, Gate
from hermes.core.home import Home
from hermes.core.json import JsonValue
from hermes.core.units import Seconds, epoch_seconds, seconds
from hermes.services.kanban import settings, workers
from hermes.services.kanban._boards import DEFAULT, Boards
from hermes.services.kanban.dispatcher import Cap, Caps, Dispatcher, TickResult, Worker, claimer, dispatch_lock
from hermes.services.kanban.spawn import ProcessSpawner, live_profiles, own_profile
from hermes.store.kanban import KanbanStore, Task, open_board
from hermes.store.kanban_details import worker_fingerprint
from hermes.store.kanban_transaction import DEFAULT_CLAIM_TTL, UNVERIFIED_WORKER
from hermes.store.kanban_workflow import ClaimLock

log = logging.getLogger("hermes.kanban.dispatcher")


class LocalProcesses:
    """This host's process table, fingerprint-checked (a pid alone is never trusted)."""

    def alive(self, worker: Worker) -> bool:
        return workers.running(worker.pid, worker.fingerprint)

    def stop(self, worker: Worker) -> None:
        if workers.same_process(worker.pid, worker.fingerprint):
            workers.terminate(worker.pid, workers.host_prefix(), worker.fingerprint)

    def claimer_alive(self, lock: ClaimLock) -> bool:
        host, _, pid = lock.partition(":")
        if host + ":" != workers.host_prefix() or not pid.isdigit():
            return True  # another host's claimer: nothing here can tell
        return workers.alive(int(pid))


@dataclass(frozen=True, slots=True)
class Plan:
    """One pass's settings, read from the dispatching profile's config at the start of the pass."""

    interval: Seconds
    failure_limit: int
    caps: Caps
    ttl: Seconds = DEFAULT_CLAIM_TTL


def plan_of(tree: settings.Tree | None, own: settings.Tree | None, *, spawns: int | None = None) -> Plan:
    kanban = tree.get("kanban") if tree is not None else None
    section: Mapping[str, JsonValue] = kanban if isinstance(kanban, dict) else {}

    def whole(name: str) -> int | None:
        value = section.get(name)
        if isinstance(value, bool) or not isinstance(value, int | float | str):
            return None
        try:
            number = int(value)
        except ValueError:
            return None
        return number if number >= 1 else None

    interval = whole("dispatch_interval_seconds") or 60
    return Plan(
        interval=seconds(max(1, interval)),
        failure_limit=settings.failure_limit(tree),
        caps=Caps(
            in_progress=Cap(whole("max_in_progress")),
            per_profile=Cap(whole("max_in_progress_per_profile")),
            spawns=Cap(spawns if spawns is not None else whole("max_spawn")),
            profiles=settings.allowlist(own),
        ),
    )


@dataclass(slots=True)
class Pass:
    """What one pass over every board did."""

    boards: dict[str, TickResult] = field(default_factory=dict)
    skipped_locked: list[str] = field(default_factory=list)


def _recorded(store: KanbanStore) -> Callable[[Task], Worker | None]:
    """The worker a running row names, with the fingerprint it was recorded with."""

    def worker_of(task: Task) -> Worker | None:
        if not task.worker_pid:
            return None
        return Worker(task.worker_pid, worker_fingerprint(store, task.id) or UNVERIFIED_WORKER)

    return worker_of


def one_pass(
    root: Path,
    home: Home,
    environ: Mapping[str, str],
    plan: Plan,
    *,
    lock: ClaimLock,
    pause: Gate,
    dry_run: bool = False,
    only: str | None = None,
    agent: tuple[str, ...] = (),
) -> Pass:
    """One tick on each board (or `only`), each under its dispatch lock."""
    boards = Boards.at(root, environ)
    profiles = live_profiles(root)
    me = own_profile(environ, home.path, root)
    done = Pass()
    slugs = [only] if only is not None else [b.slug for b in boards.listed(include_archived=False)]
    for slug in slugs:
        database = boards.database(slug, explicit=slug != DEFAULT or only is not None)
        if not database.exists():
            continue
        guard = dispatch_lock(database)
        fd = os.open(guard, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if not fs.try_lock(fd):
                done.skipped_locked.append(slug)
                continue
            store = open_board(database)
            try:
                spawner = ProcessSpawner(
                    slug,
                    database,
                    boards.workspaces(slug, explicit=True),
                    boards.logs(slug, explicit=True),
                    environ,
                    profiles,
                    me,
                    plan.ttl,
                    agent=agent,
                )
                dispatcher = Dispatcher(
                    store,
                    LocalProcesses(),
                    spawner,
                    lock,
                    plan.ttl,
                    plan.failure_limit,
                    _recorded(store),
                    pause,
                    lambda assignee: assignee.strip().lower() in profiles,
                )
                done.boards[slug] = dispatcher.tick(epoch_seconds(time.time()), plan.caps, dry_run=dry_run)
            finally:
                store.close()
        finally:
            os.close(fd)
    return done


def singleton(root: Path, environ: Mapping[str, str]) -> int | None:
    """The machine-wide dispatcher lock's descriptor, or None when another host holds it."""
    path = Boards.at(root, environ).root / "kanban" / ".dispatcher.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    if fs.try_lock(fd):
        return fd
    os.close(fd)
    return None


def serve(
    home: Home,
    environ: Mapping[str, str],
    stop: threading.Event,
    wake: threading.Event,
    *,
    on_pass: Callable[[Pass], None] | None = None,
    spawns: int | None = None,
    interval: Seconds | None = None,
    failure_limit: int | None = None,
) -> bool:
    """Dispatch every board of `home`'s root until `stop` is set (`wake` cuts a wait short). False at once
    when another dispatcher holds the root (`main`: the second gateway does not dispatch)."""
    root = home.root
    fd = singleton(root, environ)
    if fd is None:
        log.info("kanban dispatcher: another dispatcher holds %s; not dispatching", root / "kanban")
        return False
    pause = Gate(Estop.of(home), "kanban", log)
    lock = claimer()
    try:
        while not stop.is_set():
            plan = plan_of(settings.effective(home.path, environ), settings.user(home.path, environ), spawns=spawns)
            if interval is not None or failure_limit is not None:
                plan = replace(
                    plan, interval=interval or plan.interval, failure_limit=failure_limit or plan.failure_limit
                )
            try:
                done = one_pass(root, home, environ, plan, lock=lock, pause=pause)
            except Exception:  # one failed pass never stops the next
                log.exception("kanban dispatcher: pass failed")
            else:
                if on_pass is not None:
                    on_pass(done)
            wake.wait(plan.interval)
            wake.clear()
    finally:
        os.close(fd)
    return True


__all__ = ["LocalProcesses", "Pass", "Plan", "one_pass", "plan_of", "serve", "singleton"]
