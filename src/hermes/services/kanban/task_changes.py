"""`hermes kanban init`, `claim`, `heartbeat`, `set-model`, `edit` and `promote`, with `main`'s words and exit codes
(`hermes_cli/kanban.py` `_cmd_init`, `_cmd_claim`, `_cmd_heartbeat`, `_cmd_set_model`, `_cmd_edit`, `_cmd_promote`)."""

import datetime
import json
import os
import re

from hermes.core.clock import zone_or_host
from hermes.core.ids import TaskId
from hermes.core.json import JsonValue
from hermes.core.units import EpochSeconds, epoch_seconds
from hermes.services.kanban import settings
from hermes.services.kanban.listing import Request, _open
from hermes.services.kanban.dispatcher import claimer
from hermes.services.kanban.reads import _on_disk
from hermes.services.kanban.spawn import WorkerRefused, workspace_for
from hermes.services.kanban.verbs import Board, Flags, _bulk, _commented, _err, _id, _metadata, _now, _run
from hermes.store.kanban import park_deadline
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_transaction import KanbanRefused
from hermes.store.kanban_workflow import RunId
from hermes.store.kanban_writes import Backfill, Body, Change, Edit, Priority, Title

NEXT_STEP = (
    "\nNext step: start the gateway so ready tasks actually get picked up.\n  hermes gateway start\n\n"
    "The gateway hosts an embedded dispatcher that ticks every 60 seconds\nby default (config: "
    "kanban.dispatch_interval_seconds). Without a\nrunning gateway, tasks stay in 'ready' forever."
)


def init_command(request: Request) -> int:
    """`hermes kanban init`: the current board's file, created on `main`'s schema if missing."""
    slug, store = _open(request)
    store.close()
    path = request.boards.database(slug, explicit=request.board is not None)
    print(f"Kanban DB initialized at {path}")
    print()
    names = sorted(_on_disk(request.root))
    if names:
        print(f"Discovered {len(names)} profile(s) on disk; any of these can be an --assignee:")
        for name in names:
            print(f"  {name}")
    else:
        print(
            "No profiles found under ~/.hermes/profiles/.\n"
            "Create one with `hermes -p <name> setup` before assigning tasks."
        )
    print(NEXT_STEP)
    return 0


def _claim(board: Board, flags: Flags, request: Request) -> int:
    raw = flags.text("task_id") or ""
    if board.store.task(raw) is None:
        return _err(f"no such task: {raw}")
    task = _id(raw)
    ttl = flags.number("ttl") or 900
    from hermes.core.units import seconds

    claim = ClaimWriter(board.store.db).claim(task, claimer(), _now(), seconds(ttl))
    if claim is None:
        existing = board.store.task(task)
        if existing is None:
            return _err(f"no such task: {raw}")
        return _err(f"cannot claim {raw}: status={existing.status} lock={existing.claim_lock or '(none)'}")
    found = board.store.task(task)
    assert found is not None
    slug = request.boards.current(request.board)
    try:
        default = request.boards.board(slug).meta.get("default_workdir")
        place = workspace_for(
            found,
            request.boards.workspaces(slug, explicit=request.board is not None),
            slug,
            default if isinstance(default, str) else None,
        )
    except WorkerRefused as error:
        return _err(f"kanban: {error}")
    workspace = place.path
    board.writer.set_workspace(task, str(workspace), _now(), branch=place.branch)
    print(f"Claimed {task}\nWorkspace: {workspace}")
    return 0


def claim_command(request: Request) -> int:
    """`hermes kanban claim`."""
    return _run(request, lambda board, flags: _claim(board, flags, request))


def _own_run(task: str) -> RunId | None:
    """The run a dispatched worker's environment names for `task` (refused for another task)."""
    scoped = os.environ.get("HERMES_KANBAN_TASK")
    if scoped and scoped != task:
        raise KanbanRefused(f"worker is scoped to task {scoped}; refusing to mutate {task}")
    raw = os.environ.get("HERMES_KANBAN_RUN_ID", "")
    return RunId(int(raw)) if scoped == task and raw.isdigit() else None


def _heartbeat(board: Board, flags: Flags) -> int:
    raw = flags.text("task_id") or ""
    task = _id(raw)
    if not board.writer.note_heartbeat(task, flags.text("note"), _own_run(raw), _now()):
        return _err(f"cannot heartbeat {raw} (not running?)")
    print(f"Heartbeat recorded for {raw}")
    return 0


def heartbeat_command(request: Request) -> int:
    """`hermes kanban heartbeat`."""
    return _run(request, _heartbeat)


def _set_model(board: Board, flags: Flags) -> int:
    raw = flags.text("task_id") or ""
    model = flags.text("model")
    if model is not None and model.lower() in {"none", "-", "null", ""}:
        model = None
    provider = flags.text("provider")
    try:
        done = board.writer.set_model(_id(raw), model, provider, _now())
    except KanbanRefused as error:
        return _err(f"kanban: {error}", 2)
    if not done:
        return _err(f"no such task: {raw}")
    if model:
        label = f"{provider}:{model}" if provider else model
        print(f"Set model override on {raw}: {label} (applies on next dispatch)")
    else:
        print(f"Cleared model override on {raw} (worker uses its profile default)")
    return 0


def set_model_command(request: Request) -> int:
    """`hermes kanban set-model`."""
    return _run(request, _set_model)


def _edit(board: Board, flags: Flags) -> int:
    raw = flags.text("task_id") or ""
    result, summary, metadata_text = flags.text("result"), flags.text("summary"), flags.text("metadata")
    title, body, priority = flags.text("title"), flags.text("body"), flags.number("priority")
    if result is None and (summary is not None or metadata_text is not None):
        return _err("kanban edit: --summary and --metadata require --result", 2)
    if title is None and body is None and priority is None and result is None:
        return _err("kanban edit: provide --title, --body, --priority, or --result", 2)
    try:
        metadata = _metadata(metadata_text)
    except ValueError as error:
        return _err(str(error), 2)
    changes: list[Change] = []
    if title is not None:
        changes.append(Title(title))
    if body is not None:
        changes.append(Body(body))
    if priority is not None:
        changes.append(Priority(priority))
    backfill = Backfill(result, summary, metadata) if result is not None else None
    if not board.writer.edit(_id(raw), Edit(tuple(changes), backfill), _now()):
        return _err(f"cannot edit {raw} (unknown id, or --result used on a task that is not done)")
    print(f"Edited {raw}")
    return 0


def edit_command(request: Request) -> int:
    """`hermes kanban edit`."""
    return _run(request, _edit)


def _promote(board: Board, flags: Flags, request: Request) -> int:
    words = flags.words("reason")
    reason = " ".join(words).strip() if words else None
    ids = list(dict.fromkeys([flags.text("task_id") or "", *flags.words("ids")]))
    dry = flags.flag("dry_run")
    rows: list[dict[str, JsonValue]] = []
    for raw in ids:
        error = board.writer.promote(_id(raw), request.profile, reason, _now(), dry_run=dry)
        rows.append({"task_id": raw, "promoted": error is None, "dry_run": dry, "reason": reason, "error": error})
    failed = any(not r["promoted"] for r in rows)
    if flags.flag("json"):
        print(json.dumps(rows[0] if len(rows) == 1 else rows, indent=2))
        return 1 if failed else 0
    tag, label = (" (dry)", "Would promote") if dry else ("", "Promoted")
    suffix = f": {reason}" if reason else ""
    for row in rows:
        if row["promoted"]:
            print(f"{label} {row['task_id']} -> ready{tag}{suffix}")
        else:
            _err(f"cannot promote {row['task_id']}: {row['error']}")
    return 1 if failed else 0


def _deadline(reason: str | None, until: str | None, request: Request) -> EpochSeconds | None:
    """The park's wake time: `--until` beats a `SCHEDULED_UNTIL=<ISO 8601>` marker in the reason; an instant
    without offset is read in the configured Hermes timezone (`timezone`, `HERMES_TIMEZONE`), else this
    machine's. Raises `ValueError` before any write, so a park meant to be timed never silently is not."""
    tree = settings.effective(request.home, request.environ)
    named = request.environ.get("HERMES_TIMEZONE") or (tree or {}).get("timezone")
    zone, _ = zone_or_host(named if isinstance(named, str) else None, environ=request.environ)
    text = (until or "").strip()
    if text:
        try:
            moment = datetime.datetime.fromisoformat(text)
        except ValueError:
            moment = None
        if moment is None:
            raise ValueError(f"unparseable until {text!r}: expected ISO8601, e.g. 2026-10-14T09:30:00+03:00")
        return epoch_seconds((moment if moment.tzinfo else moment.replace(tzinfo=zone)).timestamp())
    if reason and "SCHEDULED_UNTIL" in reason:
        found = park_deadline(reason, zone)
        if found is None:
            raise ValueError(
                f"unreadable SCHEDULED_UNTIL marker {_marker_token(reason)!r}: expected SCHEDULED_UNTIL=<ISO8601>, "
                "e.g. SCHEDULED_UNTIL=2026-10-14T09:30:00+03:00"
            )
        return epoch_seconds(found)
    return None


def _marker_token(reason: str) -> str:
    rest = reason[reason.index("SCHEDULED_UNTIL") + len("SCHEDULED_UNTIL") :].lstrip(" =:")
    return re.split(r"[\s,;]", rest.strip(), maxsplit=1)[0].strip("`'\"()[]<>")


def _schedule(board: Board, flags: Flags, request: Request) -> int:
    words = flags.words("reason")
    reason = " ".join(words).strip() if words else None
    try:
        deadline = _deadline(reason, flags.text("until"), request)
    except ValueError as error:
        return _err(f"kanban schedule: {error}")
    suffix = f": {reason}" if reason else ""
    ids = [flags.text("task_id") or "", *flags.words("ids")]

    def park(task: TaskId) -> bool:
        return board.writer.schedule(task, reason, deadline, _own_run(task), _now())

    op = _commented(board, reason, request.profile, "SCHEDULED", park)
    return _bulk(ids, op, lambda raw: f"Scheduled {raw}{suffix}", lambda raw: f"cannot schedule {raw}")


def schedule_command(request: Request) -> int:
    """`hermes kanban schedule`."""
    return _run(request, lambda board, flags: _schedule(board, flags, request))


def promote_command(request: Request) -> int:
    """`hermes kanban promote`."""
    return _run(request, lambda board, flags: _promote(board, flags, request))


__all__ = [
    "claim_command",
    "edit_command",
    "heartbeat_command",
    "init_command",
    "promote_command",
    "schedule_command",
    "set_model_command",
]
