"""The kanban tools' handlers, on the board's store (`hermes.store`): a worker's own card (show, complete, block,
schedule, heartbeat, comment), and an orchestrator's fan-out (list, create, link, unblock). Answers are `main`'s
JSON (`tools/kanban_tools.py`: `{"ok": true, ...}` or `{"error": ...}`), so a model that learned them reads them.

A dispatcher-spawned worker is scoped to its card (`HERMES_KANBAN_TASK`): it may change no other card, and its
lifecycle writes carry its claim (`HERMES_KANBAN_RUN_ID`, `HERMES_KANBAN_CLAIM_LOCK`), so a stale worker whose
claim ended is refused by the store, never honoured. The board is the worker's pinned `HERMES_KANBAN_DB`, else
`board` or the current one.
"""

import json
import time
from collections.abc import Callable
from pathlib import Path

from hermes.core.ids import InvalidId, TaskId, task_id
from hermes.core.json import JsonMapping, JsonValue
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.store.kanban import KanbanStore, Task, open_board
from hermes.store.kanban_claims import ClaimWriter
from hermes.store.kanban_details import linked_ids, worker_context
from hermes.store.kanban_transaction import Claim, ClaimLost, KanbanRefused, claim_of
from hermes.store.kanban_workflow import SCRATCH, Directory, Start, Workspace, Worktree
from hermes.store.kanban_writes import BoardWriter
from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import ToolContext

TASK_FIELDS = tuple(
    [
        "id",
        "title",
        "body",
        "assignee",
        "status",
        "tenant",
        "priority",
        "workspace_kind",
        "workspace_path",
        "created_by",
        "created_at",
        "started_at",
        "completed_at",
        "result",
        "current_run_id",
        "model_override",
        "provider_override",
        "completion_contract",
        "last_failure_error",
    ]
)
SUMMARY_FIELDS = tuple(
    [
        "id",
        "title",
        "assignee",
        "status",
        "priority",
        "tenant",
        "workspace_kind",
        "workspace_path",
        "project_id",
        "created_by",
        "created_at",
        "started_at",
        "completed_at",
        "current_run_id",
        "model_override",
        "provider_override",
    ]
)
RUN_FIELDS = tuple(["id", "profile", "status", "outcome", "summary", "error", "metadata", "started_at", "ended_at"])
LIST_DEFAULT, LIST_MAX = 50, 200


type Args = JsonMapping  # the call's arguments as the model sent them: narrowed by the helpers below


def text_of(args: Args, name: str) -> str | None:
    value = args.get(name)
    return value if isinstance(value, str) and value.strip() else None


def int_of(args: Args, name: str) -> int | None:
    value = args.get(name)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value))
    except ValueError:
        raise Reject(f"{name} must be an integer") from None


def strings_of(args: Args, name: str) -> list[str] | None:
    """A list of strings (a single string is a one-item list, as `main` accepts it)."""
    value = args.get(name)
    if value is None:
        return None
    items: list[JsonValue] = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    if not isinstance(value, str | list):
        raise Reject(f"{name} must be a list, got {type(value).__name__}")
    return [str(v).strip() for v in items if str(v).strip()]


class Reject(Exception):
    """A refusal the model reads as `{"error": ...}`."""


def _ok(**fields: object) -> str:
    return json.dumps({"ok": True, **fields}, ensure_ascii=False)


def _now() -> EpochSeconds:
    return epoch_seconds(time.time())


def _board_path(args: Args, ctx: ToolContext) -> Path:
    pinned = (ctx.environ.get("HERMES_KANBAN_DB") or "").strip()
    if pinned:
        return Path(pinned).expanduser()
    root = ctx.home.root
    slug = str(args.get("board") or "").strip().lower()
    if not slug:
        try:
            slug = (root / "kanban" / "current").read_text(encoding="utf-8-sig").strip().lower()
        except OSError:
            slug = "default"
    if slug in ("", "default") or not (root / "kanban" / "boards" / slug).is_dir():
        if args.get("board") and slug not in ("", "default"):
            raise Reject(f"board {slug!r} does not exist")
        return root / "kanban.db"
    return root / "kanban" / "boards" / slug / "kanban.db"


def _scoped(ctx: ToolContext) -> str | None:
    """The card this session is a worker for, or None."""
    if (ctx.environ.get("HERMES_DELEGATED_CHILD_CONTEXT") or "").strip():
        return None
    return (ctx.environ.get("HERMES_KANBAN_TASK") or "").strip() or None


def _target(args: Args, ctx: ToolContext, *, own: bool) -> TaskId:
    """The card a call names, the worker's own by default; a worker may change only its own (`own`)."""
    raw = str(args.get("task_id") or "").strip() or (_scoped(ctx) or "")
    if not raw:
        raise Reject(
            "task_id is required: this session has no dispatcher-assigned task to default to. Pass an explicit "
            "task_id; discover task ids with kanban_list."
        )
    scope = _scoped(ctx)
    if own and scope and raw != scope:
        raise Reject(
            f"worker is scoped to task {scope}; refusing to mutate {raw}. Use kanban_comment to hand off "
            "information to other tasks, or kanban_create to spawn follow-up work."
        )
    try:
        return task_id(raw)
    except InvalidId:
        raise Reject(f"task {raw} not found") from None


def _claim(store: KanbanStore, task: TaskId, ctx: ToolContext, tool: str) -> Claim | None:
    """The worker's claim on its own card (None for an orchestrator acting by hand)."""
    if _scoped(ctx) != task:
        return None
    found = store.task(task)
    held = claim_of(found) if found is not None else None
    run, lock = ctx.environ.get("HERMES_KANBAN_RUN_ID", ""), ctx.environ.get("HERMES_KANBAN_CLAIM_LOCK", "")
    if held is None or str(held.run) != run.strip() or held.lock != lock.strip():
        raise Reject(
            f"{tool} refused: this worker's claim on {task} is no longer held (it expired, was reclaimed, or "
            "the run ended). Nothing changed."
        )
    return held


def _tool(fn: Callable[[Args, ToolContext, KanbanStore], str]):
    def run(args: Args, ctx: ToolContext) -> str:
        if (ctx.environ.get("HERMES_DELEGATED_CHILD_CONTEXT") or "").strip():
            return tool_error(
                "refused: delegate_task child agents are not Kanban run owners. Return findings to the parent agent."
            )
        try:
            store = open_board(_board_path(args, ctx))
        except Reject as error:
            return tool_error(str(error))
        try:
            return fn(args, ctx, store)
        except Reject as error:
            return tool_error(str(error))
        except ClaimLost as error:
            return tool_error(f"refused: {error}. Nothing changed.")
        except KanbanRefused as error:
            return tool_error(str(error))
        finally:
            store.close()

    return run


def _fields(task: Task | None, names: tuple[str, ...]) -> dict[str, object]:
    return {n: getattr(task, n, None) if task is not None else None for n in names}


def _text(args: Args, name: str, message: str | None = None) -> str:
    value = args.get(name)
    if not (value and str(value).strip()):
        raise Reject(message or f"{name} is required")
    return str(value)


@_tool
def show(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    if not str(args.get("task_id") or "").strip() and not _scoped(ctx):
        return json.dumps(
            {
                "current_task": None,
                "hint": (
                    "No dispatcher-assigned task in this session, so there is no task to show by default. Call "
                    "kanban_list to see task ids on the board, then kanban_show(task_id=<id>) for full state."
                ),
            }
        )
    task = _target(args, ctx, own=False)
    found = store.task(task)
    if found is None:
        raise Reject(f"task {task} not found")
    parents, children = linked_ids(store, task)
    waiting = BoardWriter(store.db).open_parents(task)
    events = sorted(store.events(task), key=lambda e: (e.created_at, e.id))[-50:]
    raw_timeout = (ctx.environ.get("TERMINAL_TIMEOUT") or "").strip()
    timeout: Seconds | None = seconds(int(raw_timeout)) if raw_timeout.isdigit() else None
    return json.dumps(
        {
            "task": _fields(found, TASK_FIELDS),
            "parents": parents,
            "unsatisfied_parents": [{"id": p, "status": s} for p, s in waiting],
            "children": children,
            "comments": [
                {"author": c.author, "body": c.body, "created_at": c.created_at} for c in store.comments(task)
            ],
            "events": [
                {"kind": e.kind, "payload": e.payload, "created_at": e.created_at, "run_id": e.run_id} for e in events
            ],
            "runs": [{f: getattr(r, f) for f in RUN_FIELDS} for r in sorted(store.runs(task), key=lambda r: r.id)],
            # The same briefing the worker is handed at spawn.
            "worker_context": worker_context(store, task, _now(), timeout=timeout),
        },
        ensure_ascii=False,
    )


@_tool
def list(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    if _scoped(ctx):
        raise Reject(
            "kanban_list is orchestrator-only; dispatcher-spawned workers must use kanban_complete, "
            "kanban_request_review, kanban_request_changes, kanban_block, kanban_heartbeat, or kanban_comment for "
            "their assigned task."
        )
    given = int_of(args, "limit")
    limit = LIST_DEFAULT if given is None else given
    if not 1 <= limit <= LIST_MAX:
        raise Reject("limit must be >= 1" if limit < 1 else f"limit must be <= {LIST_MAX}")
    promoted = BoardWriter(store.db).settle(_now())
    rows = store.tasks(
        assignee=text_of(args, "assignee"),
        status=text_of(args, "status"),
        tenant=text_of(args, "tenant"),
        include_archived=bool(args.get("include_archived")),
        limit=limit + 1,
    )
    shown = rows[:limit]

    def summary(task: Task) -> dict[str, object]:
        parents, children = linked_ids(store, task.id)
        return {
            **_fields(task, SUMMARY_FIELDS),
            "parents": parents,
            "children": children,
            "parent_count": len(parents),
            "child_count": len(children),
        }

    truncated = len(rows) > limit
    return json.dumps(
        {
            "tasks": [summary(t) for t in shown],
            "count": len(shown),
            "limit": limit,
            "truncated": truncated,
            "next_limit": min(limit * 2, LIST_MAX) if truncated and limit < LIST_MAX else None,
            "promoted": promoted,
        },
        ensure_ascii=False,
    )


def _landed(store: KanbanStore, task: TaskId, default: str, **extra: object) -> str:
    runs = sorted(store.runs(task), key=lambda r: r.id)
    found = store.task(task)
    return _ok(
        task_id=task,
        run_id=runs[-1].id if runs else None,
        status=found.status if found is not None else default,
        **extra,
    )


@_tool
def complete(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    task = _target(args, ctx, own=True)
    summary, result = text_of(args, "summary"), text_of(args, "result")
    if not (summary or result):
        raise Reject("provide at least one of: summary (preferred), result")
    given = args.get("metadata")
    if given is not None and not isinstance(given, dict):
        raise Reject(f"metadata must be an object/dict, got {type(given).__name__}")
    metadata: dict[str, object] | None = dict(given) if given is not None else None
    if artifacts := strings_of(args, "artifacts"):
        metadata = {**(metadata or {}), "artifacts": artifacts}
    claim = _claim(store, task, ctx, "kanban_complete")
    if claim is not None:
        ClaimWriter(store.db).complete(claim, result, summary, _now(), metadata)
    else:
        from hermes.store.kanban_writes import Verdict

        verdict = BoardWriter(store.db).complete_by_hand(
            task, _now(), result=result, summary=summary, metadata=metadata
        )
        if verdict is Verdict.PARENTS_OPEN:
            detail = ", ".join(f"{p} ({s})" for p, s in BoardWriter(store.db).open_parents(task))
            raise Reject(
                f"could not complete {task}: unsatisfied parent dependencies: {detail}; complete the "
                "parents first (done or archived)"
            )
        if verdict is Verdict.LIVE:
            raise Reject(f"kanban_complete refused: {task} is running under a live worker. Nothing changed.")
        if verdict is not Verdict.DONE:
            raise Reject(f"could not complete {task} (unknown id, stale run, or already terminal)")
    runs = sorted(store.runs(task), key=lambda r: r.id)
    return _ok(task_id=task, run_id=runs[-1].id if runs else None, attachments=[])


@_tool
def block(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    task = _target(args, ctx, own=True)
    reason = _text(args, "reason", "reason is required — explain what input you need")
    kind = text_of(args, "kind")
    if kind is not None and kind not in ("dependency", "needs_input", "capability", "transient"):
        raise Reject("kind must be one of ['capability', 'dependency', 'needs_input', 'transient'] (or omit it)")
    claim = _claim(store, task, ctx, "kanban_block")
    if claim is not None:
        ClaimWriter(store.db).block(claim, reason, _now(), kind)
    elif not BoardWriter(store.db).block_by_hand(task, reason, kind, _now()):
        raise Reject(f"could not block {task} (unknown id or not in running/ready)")
    found = store.task(task)
    return _landed(store, task, "blocked", block_kind=found.block_kind if found else kind)


@_tool
def schedule(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    task = _target(args, ctx, own=True)
    raw = args.get("reason")
    reason = str(raw).strip() or None if raw else None
    from hermes.store.kanban import park_deadline

    until_text = args.get("until")
    deadline = None
    if until_text:
        from datetime import datetime

        try:
            moment = datetime.fromisoformat(str(until_text))
        except ValueError:
            raise Reject(
                f"unparseable until {until_text!r}: expected ISO8601, e.g. 2026-10-14T09:30:00+03:00"
            ) from None
        deadline = epoch_seconds(moment.timestamp())
    elif (found_deadline := park_deadline(reason)) is not None:
        deadline = epoch_seconds(found_deadline)
    claim = _claim(store, task, ctx, "kanban_schedule")
    if not BoardWriter(store.db).schedule(task, reason, deadline, claim.run if claim else None, _now()):
        raise Reject(f"could not schedule {task} (unknown id or not in todo/ready/running/blocked)")
    return _landed(store, task, "scheduled", reason=reason)


@_tool
def heartbeat(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    task = _target(args, ctx, own=True)
    claim = _claim(store, task, ctx, "kanban_heartbeat")
    if claim is not None:
        ttl = seconds(int(ctx.environ.get("HERMES_KANBAN_CLAIM_TTL") or 900))
        ClaimWriter(store.db).heartbeat(claim, _now(), ttl)
    note = args.get("note")
    if not BoardWriter(store.db).note_heartbeat(
        task, str(note) if note else None, claim.run if claim else None, _now()
    ):
        raise Reject(f"could not heartbeat {task} (unknown id or not running)")
    return _ok(task_id=task)


def _author(ctx: ToolContext) -> str:
    return (ctx.environ.get("HERMES_PROFILE") or "").strip() or ctx.home.profile.name or "worker"


@_tool
def comment(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    if not str(args.get("task_id") or "").strip():
        raise Reject(
            "task_id is required: comments are per-task and this session has no dispatcher-assigned task to "
            "default to. Discover task ids with kanban_list, or pass the task id you mean."
        )
    task = _target(args, ctx, own=False)
    body = _text(args, "body")
    cid = BoardWriter(store.db).comment(task, _author(ctx), body, _now())
    return _ok(task_id=task, comment_id=cid)


def _workspace(args: Args) -> Workspace:
    kind, path = args.get("workspace_kind"), args.get("workspace_path")
    if kind in (None, "scratch"):
        return SCRATCH
    if kind == "dir":
        if not path:
            raise Reject("workspace_kind=dir requires workspace_path")
        return Directory(Path(str(path)))
    if kind == "worktree":
        return Worktree(Path(str(path)) if path else None)
    raise Reject(f"unknown workspace_kind: {kind}")


@_tool
def create(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    title = _text(args, "title")
    assignee = text_of(args, "assignee")
    if not assignee:
        raise Reject(
            "assignee is required — name the profile that should execute this task (the dispatcher will "
            "only spawn tasks with an assignee)"
        )
    model, provider = text_of(args, "model"), text_of(args, "provider")
    if provider and not model:
        raise Reject("'provider' requires 'model' to be set as well")
    from hermes.store.kanban_workflow import Goal, ModelPin

    runtime = int_of(args, "max_runtime_seconds")
    new = BoardWriter(store.db).create(
        title.strip(),
        _now(),
        body=text_of(args, "body"),
        assignee=assignee.strip().lower(),
        created_by=_author(ctx),
        tenant=text_of(args, "tenant") or ctx.environ.get("HERMES_TENANT") or None,
        priority=int_of(args, "priority") or 0,
        parents=[task_id(p) for p in strings_of(args, "parents") or []],
        start=Start.TRIAGE if args.get("triage") is True else Start.LAND,
        idempotency_key=text_of(args, "idempotency_key"),
        max_runtime=seconds(runtime) if runtime is not None else None,
        skills=strings_of(args, "skills"),
        workspace=_workspace(args),
        pin=ModelPin(model, provider) if model else None,
        goal=Goal(int_of(args, "goal_max_turns")) if args.get("goal_mode") is True else None,
        completion_contract=text_of(args, "completion_contract") or "local-only",
    )
    found = store.task(new)
    wait = [e for e in store.events(new) if e.kind == "dependency_wait"]
    gated_by = wait[-1].payload.get("parent") if wait and isinstance(wait[-1].payload, dict) else None
    gate: dict[str, object] = {"gated": True, "gated_by": gated_by} if wait else {"gated": False}
    landed = {k: getattr(found, k, None) for k in ("status", "workspace_kind", "workspace_path", "project_id")}
    return _ok(task_id=new, **landed, **gate, subscribed=False)


@_tool
def unblock(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    if _scoped(ctx):
        raise Reject(
            "kanban_unblock is orchestrator-only; dispatcher-spawned workers must hand off their assigned task"
        )
    if not args.get("task_id"):
        raise Reject("task_id is required")
    task = _target(args, ctx, own=True)
    if not BoardWriter(store.db).unblock(task, _now()):
        raise Reject(f"could not unblock {task} (not blocked or unknown)")
    found = store.task(task)
    return _ok(task_id=task, status=found.status if found else None)


@_tool
def link(args: Args, ctx: ToolContext, store: KanbanStore) -> str:
    parent, child = args.get("parent_id"), args.get("child_id")
    if not (parent and child):
        raise Reject("both parent_id and child_id are required")
    gated = BoardWriter(store.db).link(task_id(str(parent)), task_id(str(child)), _now())
    return _ok(parent_id=parent, child_id=child, gated=gated, **({"gated_by": parent} if gated else {}))


__all__ = ["block", "comment", "complete", "create", "heartbeat", "link", "list", "schedule", "show", "unblock"]
