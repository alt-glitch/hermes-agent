"""Scheduled jobs, the kanban board and the messaging gateway, read from the files `main` keeps.

- cron: `<profile home>/cron/jobs.json` (`{"jobs": [...]}`).
- kanban: SQLite shared by every profile of the root: the `default` board at `<root>/kanban.db`,
  others at `<root>/kanban/boards/<slug>/kanban.db`; `<root>/kanban/current` names the active one.
  Opened read-only; a board with no file yet is empty.
- gateway: `gateway.lock`, `gateway.pid`, `gateway_state.json` under the profile home.

Changing a job, moving a card, or running a job now needs the scheduler, the board's workflow
rules and the run machinery (`hermes.cron`, `hermes.services`), which this build does not have:
those verbs answer `unsupported` instead of editing the files halfway.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sqlite3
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
    raise Fail("unsupported", "creating or changing a scheduled job needs the scheduler, which this build does not "
               "have yet; use `hermes cron` from the full install")


def cron_delete(call: Call[Services], params: m.CronJobRef) -> m.Deleted:
    raise Fail("unsupported", "deleting a scheduled job must also stop its run and clear its output, which this build "
               "cannot do yet; use `hermes cron remove`")


def cron_run(call: Call[Services], params: m.CronJobRef) -> m.CronRun:
    raise Fail("unsupported", "running a job now needs the scheduler, which this build does not have yet")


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
    raise Fail("unsupported", "moving a card runs the board's workflow rules, which this build does not have yet; "
               "use `hermes kanban` from the full install")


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
    if not path.is_file():
        return ()
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error as error:
        raise Fail("internal", f"{path.name} cannot be opened: {error}") from None
    try:
        rows = connection.execute(
            "SELECT id, title, status, body, assignee, created_at, started_at, completed_at FROM tasks "
            "WHERE status != 'archived' ORDER BY priority DESC, created_at ASC").fetchall()
    except sqlite3.OperationalError as error:
        raise Fail("busy" if "locked" in str(error) else "internal", f"{path.name}: {error}") from None
    finally:
        connection.close()
    return tuple(KanbanTask(id=str(row[0]), title=str(row[1]), status=str(row[2]), body=row[3] or "",
                            assignee=row[4], updated_at=_latest(row[5:]))
                 for row in rows)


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
