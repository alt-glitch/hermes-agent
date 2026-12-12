"""Kanban calls for orchestrators and workers. A worker proves its current run on every write."""

import base64
import json
import logging
import sqlite3
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import asdict, dataclass
from functools import wraps
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

from hermes.core import clock
from hermes.core.config.views import KanbanSection
from hermes.core.home import ProfileId, ProfileState
from hermes.core.ids import SessionId, TaskId, stored_session_id, task_id
from hermes.core.redact import Redactor
from hermes.core.units import EpochSeconds, epoch_seconds, seconds
from hermes.kanban import acceptance, attachments, context, tasks
from hermes.kanban.boards import Board, Boards
from hermes.kanban.workers import still_running
from hermes.store import StoreError, open_existing_state
from hermes.store.catalog import Catalog
from hermes.store.kanban import KanbanStore, Task, TaskStatus, open_board
from hermes.store.kanban_notifications import Subscriptions, Target
from hermes.store.kanban_workflow import Goal, Start
from hermes.store.kanban_writes import BoardWriter, ClaimLost, KanbanRefused, Verdict
from hermes.store.routes import Routes
from hermes.tools.net import Http, HttpError, TooLarge, UrlPolicy, held_secrets, url_carries_secret
from hermes.tools.registry import ARG_RULES, ArgRules
from hermes.tools.registry.dispatch import tool_error
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import family_schemas

type Arguments = Mapping[str, Any]
type Reply = dict[str, Any]
_SCHEMAS = family_schemas("kanban")


def _now() -> EpochSeconds:
    return epoch_seconds(time.time())


def _strings(raw: object, key: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError(f"{key} must be a list of strings")
    return [item.strip() for item in raw if item.strip()]


@dataclass(frozen=True, slots=True)
class Call:
    ctx: ToolContext
    args: Arguments
    boards: Boards
    board: Board
    store: KanbanStore
    writer: BoardWriter
    redact: Redactor
    explicit: bool

    def text(self, key: str) -> str | None:
        raw = self.args.get(key)
        if raw is not None and not isinstance(raw, str):
            raise ValueError(f"{key} must be a string")
        return raw.strip() or None if raw else None

    def required(self, key: str) -> str:
        value = self.text(key)
        if not value:
            raise ValueError(f"{key} is required")
        return value

    def flag(self, key: str) -> bool:
        value = self.args.get(key)
        if value is None:
            return False
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be a boolean")
        return value

    def integer(self, key: str) -> int | None:
        value = self.args.get(key)
        if value is not None and (type(value) is not int or not -(2**63) <= value < 2**63):
            raise ValueError(f"{key} must be an integer")
        return value

    def target(self, *, own: bool = False) -> TaskId:
        claim = self.writer.holder
        raw = self.args.get("task_id")
        name = (str(raw).strip() if raw is not None else "") or (claim.task if claim else None)
        if not name:
            raise KanbanRefused("task_id is required. Discover task ids with kanban_list.")
        if claim and own and name != claim.task:
            raise KanbanRefused(f"worker is scoped to task {claim.task}, refusing to mutate {name}")
        return task_id(name)

    def task(self, name: TaskId) -> Task:
        record = self.store.task(name)
        if record is None:
            raise KanbanRefused(f"task {name} not found")
        return record

    def changing(self, name: TaskId) -> Task:
        """Never let an orchestrator silently take a worker's card, including a claim racing the read."""
        card = self.task(name)
        if not self.writer.holder and card.status == TaskStatus.RUNNING and card.claim_lock:
            raise KanbanRefused(f"task {name} has an active claim")
        return card

    def landed(self, name: TaskId, **extra: object) -> Reply:
        runs = self.store.runs(name)
        return dict(ok=True, task_id=name, status=self.task(name).status, run_id=runs[-1].id if runs else None, **extra)

    def files(self, name: TaskId) -> Path:
        return self.boards.attachments(self.board.slug, explicit=self.explicit) / name

    def orchestrator(self) -> None:
        if self.writer.holder is not None:
            raise KanbanRefused("only an orchestrator may route the board")


class _Operation(Protocol):
    @property
    def __name__(self) -> str: ...

    def __call__(self, call: Call, /) -> Reply: ...


def _operation(fn: _Operation) -> Callable[[Arguments, ToolContext], str]:
    # A typo in "artifacts" must be refused before a terminal write (#22923).
    allowed = set(_SCHEMAS[fn.__name__]["parameters"]["properties"]) | ARG_RULES.get(fn.__name__, ArgRules()).compat

    @wraps(fn)
    def invoke(args: Arguments, ctx: ToolContext) -> str:
        if unknown := sorted(set(args) - allowed):
            return tool_error(f"unknown argument(s): {', '.join(unknown)}. Nothing changed.")
        env = ctx.environ
        redactor = Redactor(exact_secrets=held_secrets(env))
        try:
            if env.get("HERMES_DELEGATED_CHILD_CONTEXT"):
                raise KanbanRefused("delegate_task children cannot act for the worker")
            if env.get("HERMES_CRON_SESSION") and env.get("HERMES_KANBAN_TASK"):
                raise KanbanRefused("a cron session cannot act for an inherited worker")
            boards = Boards.at(ctx.home.root, env)
            param = args.get("board")
            if param is not None and not isinstance(param, str):
                raise ValueError("board must be a slug")
            slug = boards.resolve(param)
            worker = bool(env.get("HERMES_KANBAN_TASK"))
            if worker and slug != env.get("HERMES_KANBAN_BOARD", slug):
                raise KanbanRefused("worker cannot switch boards")
            explicit = param is not None and not worker
            path = boards.database(slug, explicit=explicit)
            if worker and not path.is_file():
                raise ClaimLost("assigned board no longer exists")
            with closing(open_board(path)) as store:
                writer = BoardWriter(store.db, holder=tasks.owner(store, env, _now()))
                result = fn(Call(ctx, args, boards, boards.board(slug), store, writer, redactor, explicit))
                return json.dumps(result, ensure_ascii=False)
        except (KanbanRefused, ValueError, OSError, StoreError, sqlite3.Error, TooLarge, HttpError) as error:
            return tool_error(redactor.redact(str(error)))

    return invoke


@_operation
def kanban_show(call: Call) -> Reply:
    if call.args.get("task_id") is None and not call.writer.holder:
        return {"current_task": None, "hint": "Call kanban_list to see task ids, then kanban_show(task_id=<id>)."}
    return context.detail(call.store, call.task(call.target()))


@_operation
def kanban_list(call: Call) -> Reply:
    call.orchestrator()
    limit = call.integer("limit")
    if limit is None:
        limit = 50
    if not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    promoted = call.writer.settle(_now())
    rows = call.store.tasks(
        assignee=call.text("assignee"),
        status=call.text("status"),
        tenant=call.text("tenant"),
        include_archived=call.flag("include_archived"),
        limit=limit + 1,
    )
    shown = [context.summary(call.store, task) for task in rows[:limit]]
    return dict(
        tasks=shown,
        count=len(shown),
        limit=limit,
        truncated=len(rows) > limit,
        next_limit=min(2 * limit, 200) if len(rows) > limit and limit < 200 else None,
        promoted=promoted,
    )


def _session(call: Call, source: Task | None) -> SessionId | None:
    if source and source.session_id:
        return stored_session_id(source.session_id)
    db = open_existing_state(call.ctx.home.path)
    if db is not None:
        with closing(db):
            for candidate in (call.text("session_id"), call.ctx.session_id):
                if candidate and Catalog(db).get(candidate):
                    return stored_session_id(candidate)
    return None


def _subscribe(call: Call, name: TaskId) -> bool:
    """Use the calling session's trusted source, never a model-supplied session id."""
    ctx = call.ctx
    if (
        call.writer.holder
        or ctx.environ.get("HERMES_CRON_SESSION")
        or not ctx.config.view(KanbanSection).auto_subscribe_on_create
    ):
        return False
    try:
        db = open_existing_state(ctx.home.path)
        if db is None:
            return False
        with closing(db):
            session = Catalog(db).get(ctx.session_id)
            if not session:
                return False
            origin = Routes(db).origin(session.tip) or Routes(db).origin(session.id)
        profile = ctx.home.profile.name
        if origin and origin.get("platform") and origin.get("chat_id"):
            fields = {k: origin[k] for k in ("guild_id", "scope_id", "parent_chat_id", "thread_id") if origin.get(k)}
            target = Target(
                str(origin["platform"]),
                str(origin["chat_id"]),
                str(origin.get("thread_id") or ""),
                user_id=origin.get("user_id"),
                user_id_alt=origin.get("user_id_alt"),
                chat_type=origin.get("chat_type"),
                notifier_profile=profile,
                delivery_mode="notify+wake",
                delivery_metadata=fields,
            )
        elif ctx.platform in ("tui", "desktop"):
            target = Target("tui", session.id, notifier_profile=profile)
        else:
            return False
        return Subscriptions(call.store.db).add(name, target, int(_now()), automatic=True)
    except OSError, ValueError, sqlite3.Error, StoreError:
        logging.getLogger(__name__).warning("could not subscribe the originating chat to %s", name)
        return False


@_operation
def kanban_create(call: Call) -> Reply:
    source = call.task(call.writer.holder.task) if call.writer.holder else None
    kind = call.text("workspace_kind")
    path = call.text("workspace_path")
    choice = None
    if kind in ("worktree", "dir", "scratch"):
        choice = tasks.workspace(call.board, kind, Path(path).expanduser() if path else None)
    elif kind or path:
        raise ValueError("workspace_kind must be scratch, worktree or dir")
    project = call.args.get("project", call.args.get("project_id"))
    if project is not None and not isinstance(project, str):
        raise ValueError("project must be an id or slug")
    work, link = tasks.resolve_workspace(call.ctx.home.path, call.board, choice, project, source=source)
    status = call.text("initial_status")
    if status not in (None, "blocked", "running"):
        raise ValueError("initial_status must be running or blocked")
    start = Start.BLOCKED if status == "blocked" else Start.TRIAGE if call.flag("triage") else Start.LAND
    duration = call.integer("max_runtime_seconds")
    body = call.text("body")
    name = call.writer.create(
        call.redact.redact(call.required("title")),
        _now(),
        body=call.redact.redact(body) if body else None,
        assignee=ProfileId.parse(call.required("assignee")).name,
        created_by=call.ctx.home.profile.name,
        parents=[task_id(parent) for parent in _strings(call.args.get("parents"), "parents")],
        tenant=call.text("tenant") or (source.tenant if source else None),
        priority=call.integer("priority") or 0,
        start=start,
        idempotency_key=call.text("idempotency_key"),
        max_runtime=seconds(duration) if duration is not None else None,
        skills=tasks.skill_names(_strings(call.args.get("skills"), "skills")),
        workspace=work,
        project=link,
        pin=tasks.model_pin(call.text("model"), call.text("provider")),
        session=_session(call, source),
        goal=Goal(call.integer("goal_max_turns")) if call.flag("goal_mode") else None,
        completion_contract=tasks.completion_contract(call.text("completion_contract")),
    )
    task = call.task(name)
    result = dict(
        ok=True,
        task_id=name,
        status=task.status,
        workspace_kind=task.workspace_kind,
        workspace_path=task.workspace_path,
        project_id=task.project_id,
        gated=task.status == TaskStatus.TODO,
        subscribed=_subscribe(call, name),
    )
    if task.status == TaskStatus.TODO and (parents := call.writer.open_parents(name)):
        result["gated_by"] = parents[0][0]
    return result


@_operation
def kanban_link(call: Call) -> Reply:
    parent, child = task_id(call.required("parent_id")), task_id(call.required("child_id"))
    gated = call.writer.link(parent, child, _now())
    return dict(ok=True, parent_id=parent, child_id=child, gated=gated, **({"gated_by": parent} if gated else {}))


@_operation
def kanban_unblock(call: Call) -> Reply:
    call.orchestrator()
    name = call.target()
    if not call.writer.unblock(name, _now()):
        raise KanbanRefused(f"could not unblock {name} (not blocked or unknown)")
    return dict(ok=True, task_id=name, status=call.task(name).status)


@_operation
def kanban_comment(call: Call) -> Reply:
    name = task_id(call.required("task_id"))
    key = call.writer.comment(name, call.ctx.home.profile.name, call.redact.redact(call.required("body")), _now())
    return dict(ok=True, task_id=name, comment_id=key)


@_operation
def kanban_heartbeat(call: Call) -> Reply:
    name = call.target(own=True)
    claim = call.writer.holder
    if claim is None:
        raise KanbanRefused("only the assigned worker can heartbeat its run")
    note = call.text("note")
    call.writer.heartbeat(claim, _now(), note=call.redact.redact(note) if note else None)
    return dict(ok=True, task_id=name)


@_operation
def kanban_block(call: Call) -> Reply:
    name = call.target(own=True)
    task = call.changing(name)
    kind, reason = call.text("kind"), call.redact.redact(call.required("reason"))
    if task.goal_mode and kind not in ("dependency", "needs_input"):
        raise KanbanRefused("goal_mode tasks may only block for a dependency or needs_input")
    if claim := call.writer.holder:
        call.writer.block(claim, reason, _now(), kind)
    elif not BoardWriter(call.store.db, expected=task).block_by_hand(name, reason, kind, _now()):
        raise KanbanRefused(f"cannot block {name}")
    return call.landed(name, block_kind=call.task(name).block_kind)


@_operation
def kanban_schedule(call: Call) -> Reply:
    name = call.target(own=True)
    task = call.changing(name)
    if task.goal_mode:
        raise KanbanRefused("goal_mode tasks cannot be scheduled")
    zone, _ = clock.zone_or_host(
        call.ctx.environ.get("HERMES_TIMEZONE") or call.ctx.config.get("timezone"), environ=call.ctx.environ
    )
    raw = call.text("reason")
    reason = call.redact.redact(raw) if raw else None
    until = tasks.deadline(reason, call.text("until"), zone)
    writer = BoardWriter(call.store.db, expected=task, holder=call.writer.holder)
    writer.schedule(name, _now(), reason, until)
    return call.landed(name, reason=reason)


@_operation
def kanban_request_changes(call: Call) -> Reply:
    name = call.target(own=True)
    call.changing(name)
    implementer = call.writer.request_changes(name, _now(), call.redact.redact(call.required("reason")))
    return call.landed(name, implementer=implementer)


def _handoff(call: Call, *, review: bool) -> Reply:
    name = call.target(own=True)
    task = call.changing(name)
    raw_summary, raw_result = call.text("summary"), call.text("result")
    summary = call.redact.redact(raw_summary) if raw_summary else None
    result = call.redact.redact(raw_result) if raw_result else None
    if not (summary or result):
        raise KanbanRefused("provide at least one of: summary (preferred), result")
    raw = call.args.get("metadata")
    if raw is not None and not isinstance(raw, dict):
        raise ValueError("metadata must be an object")
    metadata = call.redact.walk(raw or {})
    if not isinstance(metadata, dict):
        raise ValueError("invalid metadata")
    claim = call.writer.holder
    if claim:
        metadata["worker_session_id"] = call.ctx.session_id
    if reviewer := call.text("reviewer"):
        profile = ProfileId.parse(reviewer)
        if call.ctx.home.store.state(profile) != ProfileState.LIVE:
            raise KanbanRefused(f"reviewer profile {reviewer!r} is not installed")
        reviewer = profile.name
    for child in _strings(call.args.get("created_cards"), "created_cards"):
        found = call.store.task(task_id(child))
        if found is None or (
            found.created_by not in (task.id, task.assignee)
            and child not in context.summary(call.store, task)["children"]
        ):
            raise KanbanRefused(f"created_cards: {child} is missing or was not created by this worker")
    scratch = call.boards.workspaces(call.board.slug, explicit=call.explicit) / name
    managed = task.workspace_kind == "scratch" and task.workspace_path and Path(task.workspace_path) == scratch
    paths = list(
        dict.fromkeys(
            _strings(metadata.get("artifacts"), "artifacts") + _strings(call.args.get("artifacts"), "artifacts")
        )
    )
    if paths:
        metadata["artifacts"] = paths
    author = "kanban_request_review" if review else "kanban_complete"
    writer = BoardWriter(call.store.db, expected=task, holder=claim)
    if not review:
        writer = acceptance.prepare(writer, task, metadata, call.ctx.home, call.ctx.environ)
    with attachments.preserve(call.files(name), scratch if managed else None, paths, author) as uploads:
        if review:
            writer.request_review(name, _now(), summary or "", reviewer, metadata or None, uploads=uploads)
        elif claim:
            writer.complete(claim, result, summary, _now(), metadata or None, uploads=uploads)
        else:
            verdict = writer.complete_by_hand(
                name,
                _now(),
                result=result,
                summary=summary,
                metadata=metadata or None,
                uploads=uploads,
                worker_alive=still_running,
            )
            if verdict != Verdict.DONE:
                raise KanbanRefused(f"cannot complete {name}: {verdict.value}")
    if review:
        return call.landed(name)
    runs = call.store.runs(name)
    return dict(
        ok=True,
        task_id=name,
        run_id=runs[-1].id if runs else None,
        attachments=[asdict(a) for a in call.store.attachments(name)],
    )


@_operation
def kanban_complete(call: Call) -> Reply:
    return _handoff(call, review=False)


@_operation
def kanban_request_review(call: Call) -> Reply:
    return _handoff(call, review=True)


def _upload(call: Call, name: TaskId, filename: str, data: bytes, mime: str | None) -> Reply:
    with attachments.stage(call.files(name), filename, data, mime, "agent") as upload:
        key = call.writer.attach(name, upload, _now())
    return dict(ok=True, task_id=name, attachment_id=key, size=len(data))


@_operation
def kanban_attach(call: Call) -> Reply:
    name = call.target(own=True)
    call.task(name)
    raw = call.required("content_base64")
    if len(raw) > 4 * ((attachments.MAX_BYTES + 2) // 3):
        raise ValueError("attachment exceeds 25 MB limit")
    return _upload(
        call, name, call.required("filename"), base64.b64decode(raw, validate=True), call.text("content_type")
    )


@_operation
def kanban_attach_url(call: Call) -> Reply:
    name = call.target(own=True)
    call.task(name)
    url = call.required("url")
    held = held_secrets(call.ctx.environ)

    def guard(address: str) -> None:
        if url_carries_secret(address, held):
            raise ValueError("refusing a URL containing credentials")

    http = Http(call.ctx.environ, UrlPolicy(), call.ctx.cancel)
    response = http.get(url, max_bytes=attachments.MAX_BYTES, gate=guard)
    filename = call.text("filename") or call.text("title") or unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    mime = call.text("content_type") or response.headers.get("content-type", "").split(";")[0] or None
    return _upload(call, name, filename or "download", response.body, mime)


@_operation
def kanban_attachments(call: Call) -> Reply:
    name = call.target()
    call.task(name)
    return dict(ok=True, task_id=name, attachments=[asdict(a) for a in call.store.attachments(name)])
