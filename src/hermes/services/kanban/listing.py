"""`hermes kanban list` and `hermes kanban boards list`: the board as `main` prints it."""

import json
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

from hermes.kanban.boards import BoardError, Boards, slug_of
from hermes.store.kanban import open_board, snapshot_board

if TYPE_CHECKING:
    from argparse import Namespace

    from hermes.core.home import Home
    from hermes.store.kanban import KanbanStore, Task

Say = Callable[[str], None]
ICONS = {
    "triage": "◇",
    "todo": "◻",
    "scheduled": "⏱",
    "ready": "▶",
    "running": "●",
    "blocked": "⊘",
    "review": "◎",
    "done": "✓",
    "archived": "—",
}
TASK_FIELDS = (
    "id",
    "title",
    "body",
    "assignee",
    "status",
    "priority",
    "tenant",
    "workspace_kind",
    "workspace_path",
    "branch_name",
    "project_id",
    "created_by",
    "created_at",
    "started_at",
    "completed_at",
    "result",
    "skills",
    "max_runtime_seconds",
    "max_retries",
    "model_override",
    "provider_override",
    "session_id",
    "workflow_template_id",
    "current_step_key",
    "completion_contract",
    "last_failure_error",
    "scheduled_until",
)


@dataclass(frozen=True)
class Request:
    """One kanban command line: where, which board, its flags (argparse's namespace)."""

    boards: Boards
    board: str | None  # `--board`, as typed
    args: Namespace
    profile: str
    home: Home
    look: bool = False  # the command only reads: it gets a private copy of the board (`snapshot_board`)


def _open(request: Request) -> tuple[str, KanbanStore]:
    """The board the command means; a command that only looks gets a private copy, so the home is never
    written (`snapshot_board`)."""
    chosen = slug_of(request.board)
    if chosen is not None and not request.boards.exists(chosen):
        raise BoardError(f"board {chosen!r} does not exist")
    slug = request.boards.resolve(chosen)
    path = request.boards.database(slug, explicit=chosen is not None)
    return slug, snapshot_board(path) if request.look else open_board(path)


def task_dict(task: Task) -> dict[str, object]:
    data = {name: getattr(task, name) for name in TASK_FIELDS}
    data["skills"] = list(task.skills) if task.skills else []
    return data


def task_line(task: Task) -> str:
    tenant = f" [{task.tenant}]" if task.tenant else ""
    assignee = task.assignee or "(unassigned)"
    return f"{ICONS.get(task.status, '?')} {task.id}  {task.status:8s}  {assignee:20s}{tenant}  {task.title}"


def list_tasks(request: Request, say: Say) -> int:
    args = request.args
    assignee = args.assignee or (request.profile if args.mine else None)
    try:
        slug, store = _open(request)
    except BoardError as error:
        print(f"kanban: {error}", file=sys.stderr)
        return 1
    try:
        from hermes.services.kanban.verbs import list_settle

        # `main`: "cheap mini-dispatch so list reflects dependencies cleared since the last tick", and the moves are
        # kept. Asked of the private copy first, so a board with nothing to settle is only read.
        if list_settle(store):
            with request.boards.lock(), closing(open_board(store.db.path)) as board:
                list_settle(board)
        tasks = store.tasks(
            status=args.status,
            assignee=assignee,
            tenant=args.tenant,
            session_id=args.session,
            include_archived=args.archived,
            order=getattr(args, "sort", None),
        )
    finally:
        store.close()
    tasks = [
        t
        for t in tasks
        if (args.workflow_template_id is None or t.workflow_template_id == args.workflow_template_id)
        and (args.current_step_key is None or t.current_step_key == args.current_step_key)
    ]
    if args.json:
        say(json.dumps([task_dict(t) for t in tasks], indent=2, ensure_ascii=False, default=str))
        return 0
    others = len(request.boards.listed(include_archived=False)) - 1
    if others > 0:
        say(f"Board: {slug} ({others} other board{'s' if others != 1 else ''} — `hermes kanban boards list`)\n")
    if not tasks:
        say("(no matching tasks)")
        return 0
    for task in tasks:
        say(task_line(task))
    return 0


# `main`'s default workflow columns, in board order (`kanban_workflow.DEFAULT_WORKFLOW`).
STATUS_ORDER = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done")


class BoardStats(TypedDict):
    by_status: dict[str, int]
    by_assignee: dict[str, dict[str, int]]
    oldest_ready_age_seconds: int | None
    now: int


def board_stats(tasks: list[Task], now: int) -> BoardStats:
    """Per-status and per-assignee counts of the tasks not archived, and how long the oldest `ready` one
    has waited (the staleness signal)."""
    live = [t for t in tasks if t.status != "archived"]
    by_status: dict[str, int] = {}
    by_assignee: dict[str, dict[str, int]] = {}
    for task in live:
        by_status[task.status] = by_status.get(task.status, 0) + 1
        if task.assignee is not None:
            mine = by_assignee.setdefault(task.assignee, {})
            mine[task.status] = mine.get(task.status, 0) + 1
    ready = [t.created_at for t in live if t.status == "ready" and t.created_at is not None]
    # `main` counts with `GROUP BY status` and `GROUP BY assignee, status`: keys in SQLite's group order.
    by_status = dict(sorted(by_status.items()))
    by_assignee = {who: dict(sorted(counts.items())) for who, counts in sorted(by_assignee.items())}
    return {"by_status": by_status, "by_assignee": by_assignee,
            "oldest_ready_age_seconds": now - min(ready) if ready else None, "now": now}


def stats(request: Request, say: Say) -> int:
    try:
        _slug, store = _open(request)
    except BoardError as error:
        print(f"kanban: {error}", file=sys.stderr)
        return 1
    try:
        found = board_stats(store.tasks(include_archived=True), int(time.time()))
    finally:
        store.close()
    if request.args.json:
        say(json.dumps(found, indent=2))
        return 0
    lines = ["By status:", *(f"  {status:8s}  {found['by_status'].get(status, 0)}" for status in STATUS_ORDER)]
    if found["by_assignee"]:
        lines += ["", "By assignee:"]
        lines += [f"  {who:20s}  " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
                  for who, counts in sorted(found["by_assignee"].items())]
    if found["oldest_ready_age_seconds"] is not None:
        lines += ["", f"Oldest ready task age: {int(found['oldest_ready_age_seconds'])}s"]
    for line in lines:
        say(line)
    return 0


def _counts(boards: Boards, slug: str) -> dict[str, int]:
    path = boards.database(slug, explicit=True)
    if not path.exists():
        return {}
    try:
        store = snapshot_board(path)
        try:
            counts: dict[str, int] = {}
            for task in store.tasks(include_archived=True):
                counts[task.status] = counts.get(task.status, 0) + 1
            return dict(sorted(counts.items()))  # main's GROUP BY order
        finally:
            store.close()
    except Exception:  # main: a board that cannot be read counts as empty
        return {}


def list_boards(request: Request, say: Say) -> int:
    boards = request.boards
    listed = boards.listed(include_archived=bool(getattr(request.args, "all", False)))
    current = boards.current()
    rows: list[dict[str, Any]] = []
    for board in listed:
        counts = _counts(boards, board.slug)
        meta: dict[str, Any] = {
            "slug": board.slug,
            "name": board.name,
            "description": "",
            "icon": "",
            "color": "",
            "default_workdir": None,
            "project_id": None,
            "created_at": None,
            "archived": False,
            **board.meta,
        }
        meta.update(
            slug=board.slug,
            db_path=str(boards.database(board.slug, explicit=True)),
            is_current=board.slug == current,
            counts=counts,
            total=sum(counts.values()),
        )
        rows.append(meta)
    if getattr(request.args, "json", False):
        say(json.dumps(rows, indent=2, ensure_ascii=False, default=str))
        return 0
    say(f"{'':2s}  {'SLUG':24s}  {'NAME':28s}  COUNTS")
    for row in rows:
        name = (row.get("name") or "") + (" [archived]" if row.get("archived") else "")
        counts = ", ".join(f"{k}={v}" for k, v in sorted(row["counts"].items())) or "(empty)"
        say(f"{'●' if row['is_current'] else ' ':2s}  {row['slug']:24s}  {name:28s}  {counts}")
    say(f"\nCurrent board: {current}")
    if len(rows) > 1:
        say("Switch boards with `hermes kanban boards switch <slug>`.")
    return 0


def request_of(home: Home, environ: Mapping[str, str], args: Namespace, profile: str, *,
               look: bool = False) -> Request:
    return Request(Boards.at(home.root, environ), getattr(args, "board", None), args, profile, home, look)
