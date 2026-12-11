"""Scheduled jobs, the kanban board and the messaging gateway, read from the files `main` keeps.

- cron: `<profile home>/cron/jobs.json` (`{"jobs": [...]}`).
- kanban: SQLite shared by every profile of the root: the `default` board at `<root>/kanban.db`,
  others at `<root>/kanban/boards/<slug>/kanban.db`; `<root>/kanban/current` names the active one.
  Opened read-only; a board with no file yet is empty.
- gateway: `gateway.lock`, `gateway.pid`, `gateway_state.json` under the profile home.

Jobs are created, changed, removed and run through `hermes.cron`'s `cronjob_manage`, the one writer
`hermes cron` uses too (`main`'s checks, locks and wording); a run is handed to the scheduler serving
the home (the gateway's), so with none running `cron.run` answers `unsupported`. Boards are read
through `hermes.store.kanban`; `kanban.move` runs the board's workflow rules through the store's writer
(`BoardWriter.move_card`, the same gates as the `hermes kanban` verbs).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from hermes.core import fs
from hermes.rpc import methods as m
from hermes.rpc.handlers._gateway import read as read_gateway
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import CronJob, CronJobId, KanbanTask, PlatformStatus

if TYPE_CHECKING:
    from hermes.rpc._app import Services
    from hermes.store.kanban import Task

# The board's columns in the dashboard's order (`main`'s default workflow).
COLUMNS = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done")
_BOARD = re.compile(r"[a-z0-9][a-z0-9\-_]{0,63}")
_PLATFORM_STATES: Mapping[str, Literal["connected", "connecting", "disconnected", "error", "disabled"]] = {
    "connected": "connected", "connecting": "connecting", "retrying": "connecting", "disconnected": "disconnected",
    "paused": "disconnected", "fatal": "error", "disabled": "disabled"}


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.CRON_LIST)(cron_list)
    handlers.add(m.CRON_SAVE)(cron_save)
    handlers.add(m.CRON_DELETE)(cron_delete)
    handlers.add(m.CRON_RUN)(cron_run)
    handlers.add(m.KANBAN_BOARD)(kanban_board)
    handlers.add(m.KANBAN_MOVE)(kanban_move)
    handlers.add(m.GATEWAY_STATUS)(gateway_status)


# Cron.


def cron_list(call: Call[Services], params: m.Empty) -> m.CronJobs:
    raw = fs.read_json(call.services.home.path / "cron" / "jobs.json")
    if isinstance(raw, fs.Corrupt):
        raise Fail("internal", f"cron/jobs.json cannot be read: {raw.reason}")
    jobs = raw.get("jobs") if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    if isinstance(jobs, dict):  # an id-keyed map some tools write
        jobs = [{"id": key, **value} for key, value in jobs.items() if isinstance(value, dict)]
    return m.CronJobs(jobs=tuple(_job(job) for job in (jobs or ()) if isinstance(job, dict) and job.get("id")))


def cron_save(call: Call[Services], params: m.SaveCronJob) -> CronJob:
    if params.id is None:
        made = _manage(call, action="create", name=params.name, schedule=params.schedule, prompt=params.prompt,
                       deliver=params.deliver, paused=not params.enabled)
        return _job(_stored(call, str(made["job_id"])))
    job = _stored(call, params.id)
    shown = _job(job)
    changes = {key: value for key, value in (("name", params.name), ("prompt", params.prompt),
                                             ("deliver", params.deliver)) if getattr(shown, key) != value}
    if params.schedule.strip() != shown.schedule:
        changes["schedule"] = params.schedule
    if changes:
        _manage(call, action="update", job_id=params.id, **changes)
    if params.enabled != shown.enabled:
        _manage(call, action="resume" if params.enabled else "pause", job_id=params.id)
    return _job(_stored(call, params.id))


def cron_delete(call: Call[Services], params: m.CronJobRef) -> m.Deleted:
    try:
        _stored(call, params.id)
    except Fail as missing:
        if missing.kind == "not_found":
            return m.Deleted(deleted=False)
        raise
    _manage(call, action="remove", job_id=params.id)
    return m.Deleted(deleted=True)


def cron_run(call: Call[Services], params: m.CronJobRef) -> m.CronRun:
    _stored(call, params.id)
    answer = _manage(call, action="run", job_id=params.id)
    job = answer.get("job")
    if isinstance(job, dict) and job.get("executed") is False and job.get("execution_skipped"):
        raise Fail("conflict", str(job["execution_skipped"]))
    return m.CronRun(session=None)  # queued: the scheduler starts the run within a tick, in a fresh session


def _stored(call: Call[Services], job_id: str) -> Mapping[str, Any]:
    """The job as `hermes.cron` shows it (`view`), by exact id."""
    from datetime import UTC, datetime

    from hermes.cron.jobs import Store, StoreError, view

    try:
        record = Store(call.services.home, lambda: datetime.now(UTC)).read().find(job_id)
    except StoreError as error:
        raise Fail("internal", str(error)) from None
    if record is None:
        raise Fail("not_found", f"no scheduled job {job_id!r}", path="$.id")
    return view(record)


def _manage(call: Call[Services], **args: Any) -> dict[str, Any]:
    """One `cronjob_manage` action as `hermes cron` runs it (`hermes.cli.commands.cron._api`); its
    refusal becomes the wire's error (no scheduler: `unsupported`)."""
    from hermes.core.config.store import ConfigStore
    from hermes.cron.tool.manage import NO_SCHEDULER, cronjob_manage
    from hermes.tools.types import ConversationState, ToolContext

    home, environ = call.services.home, dict(os.environ)
    config = ConfigStore(home.path).load(lookup=environ.get)
    tool = ToolContext(home=home, cwd=home.path, environ=environ, config=config, session_id="rpc",
                       platform=call.connection.client or "rpc", state=ConversationState(), async_delivery=False)
    answer = json.loads(cronjob_manage({k: v for k, v in args.items() if v is not None}, tool))
    if answer.get("success") is False or (answer.get("error") and "job" not in answer):
        message = str(answer.get("error") or "the job could not be changed")
        raise Fail("unsupported" if message == NO_SCHEDULER else "not_found" if "not found" in message
                   else "invalid_params", message)
    return answer


def _job(job: Mapping[str, Any]) -> CronJob:
    schedule = job.get("schedule")
    shown = job.get("schedule_display") or (schedule.get("display") or schedule.get("expr")
                                            if isinstance(schedule, dict) else schedule)
    status = job.get("last_status")
    deliver = job.get("deliver")
    return CronJob(
        id=CronJobId(str(job["id"])), name=str(job.get("name") or job["id"]), schedule=str(shown or ""),
        prompt=str(job.get("prompt") or ""), enabled=job.get("enabled", True) is not False,
        next_run_at=_instant(job.get("next_run_at")), last_run_at=_instant(job.get("last_run_at")),
        last_status=None if status is None else "running" if status == "running" else "ok" if status == "ok"
        else "error",
        deliver=",".join(map(str, deliver)) if isinstance(deliver, list) else str(deliver or "local"))


def _instant(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return dt.datetime.fromisoformat(value.strip()).timestamp()
    except ValueError:
        return None


# Kanban.


def kanban_board(call: Call[Services], params: m.GetBoard) -> m.KanbanBoard:
    root = _kanban_root(call.services.home.root)
    board = _board(root, params.board)
    path = root / "kanban.db" if board == "default" else root / "kanban" / "boards" / board / "kanban.db"
    if board != "default" and not path.parent.is_dir():
        raise Fail("not_found", f"no board {board!r}", path="$.board")
    return m.KanbanBoard(board=board, columns=COLUMNS, tasks=_tasks(path))


def kanban_move(call: Call[Services], params: m.MoveTask) -> KanbanTask:
    """A card dragged to another column, through the board's own writer: `main`'s manual matrix, then the
    gates of the verb behind the target (`invalid_params` for a move the matrix does not offer,
    `conflict` for a gate: open parents, no evidence, a live worker)."""
    import sqlite3
    import time

    from hermes.core.ids import InvalidId, task_id
    from hermes.core.units import epoch_seconds
    from hermes.store.kanban import TaskStatus, open_board
    from hermes.store.kanban_transaction import KanbanRefused, UnknownTask
    from hermes.store.kanban_writes import BoardWriter, NotAllowed

    root = _kanban_root(call.services.home.root)
    board = _board(root, params.board)
    path = root / "kanban.db" if board == "default" else root / "kanban" / "boards" / board / "kanban.db"
    if not path.is_file():
        raise Fail("not_found", f"no task {params.task!r} on board {board!r}", path="$.task")
    try:
        task, target = task_id(params.task), TaskStatus(params.status)
    except (InvalidId, ValueError) as error:
        raise Fail("invalid_params", str(error), path="$.status") from None
    store = open_board(path)
    try:
        BoardWriter(store.db).move_card(task, target, epoch_seconds(time.time()))
        moved = store.task(task)
    except UnknownTask as error:
        raise Fail("not_found", str(error), path="$.task") from None
    except NotAllowed as error:
        raise Fail("invalid_params", str(error), path="$.status") from None
    except KanbanRefused as error:
        raise Fail("conflict", str(error)) from None
    except sqlite3.OperationalError as error:
        raise Fail("busy" if "locked" in str(error) else "internal", f"{path.name}: {error}") from None
    finally:
        store.close()
    if moved is None:
        raise Fail("not_found", f"no such task: {task}", path="$.task")
    return _wire_task(moved)


def _kanban_root(root: Path) -> Path:
    override = os.environ.get("HERMES_KANBAN_HOME", "").strip()
    return Path(override).expanduser() if override else root


def _board(root: Path, requested: str | None) -> str:
    if requested is not None:
        slug = requested.strip().lower()
        if not _BOARD.fullmatch(slug):
            raise Fail("invalid_params", f"{requested!r} is not a board name", path="$.board")
        return slug
    try:
        current = fs.read_text_tolerant(root / "kanban" / "current").strip().lower()
    except OSError:
        return "default"
    exists = current == "default" or (root / "kanban" / "boards" / current).is_dir()
    return current if _BOARD.fullmatch(current) and exists else "default"


def _tasks(path: Path) -> tuple[KanbanTask, ...]:
    """The board's live tasks (not archived) in `main`'s order, through the store's reader; a board
    with no file yet is empty (reading never creates one)."""
    if not path.is_file():
        return ()
    import sqlite3

    from hermes.store.kanban import open_board

    try:
        board = open_board(path)
    except (sqlite3.Error, OSError) as error:
        raise Fail("busy" if "locked" in str(error) else "internal", f"{path.name} cannot be opened: {error}") from None
    try:
        tasks = board.tasks()
    except sqlite3.OperationalError as error:
        raise Fail("busy" if "locked" in str(error) else "internal", f"{path.name}: {error}") from None
    finally:
        board.close()
    return tuple(_wire_task(t) for t in tasks)


def _wire_task(t: Task) -> KanbanTask:
    return KanbanTask(id=str(t.id), title=str(t.title), status=str(t.status), body=t.body or "",
                      assignee=t.assignee, updated_at=_latest((t.created_at, t.started_at, t.completed_at)))


def _latest(stamps: tuple[Any, ...]) -> float | None:
    numbers = [float(stamp) for stamp in stamps if isinstance(stamp, (int, float))]
    return max(numbers) if numbers else None


# Gateway.


def gateway_status(call: Call[Services], params: m.Empty) -> m.GatewayStatus:
    facts = read_gateway(call.services.home.path)
    platforms = facts.state.get("platforms")
    running = facts.pid is not None
    rows = []
    for name, entry in sorted(platforms.items() if isinstance(platforms, dict) else ()):
        if ":" in str(name) or not isinstance(entry, dict):
            continue  # a multiplexed profile's platform: that profile's own status shows it
        state = _PLATFORM_STATES.get(str(entry.get("state")), "disconnected")
        state = state if running or state == "disabled" else "disconnected"
        rows.append(PlatformStatus(name=str(name), state=state, detail=str(entry.get("error_message") or "")))
    return m.GatewayStatus(running=running, pid=facts.pid, platforms=tuple(rows))
