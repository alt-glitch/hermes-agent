"""The `hermes kanban` verbs that change a board, with `main`'s screens and exit codes.

Each verb reads its flags once (`Flags`), opens the board the command means, makes one write per task
through `hermes.store.kanban_writes.BoardWriter`, and prints what `main` prints. A refusal the board
gives (`KanbanRefused`) is printed as `main` prints its `ValueError`s: `kanban: <message>` on stderr,
exit 1; a flag `main` refuses before touching the board exits 2.
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from hermes.core.ids import InvalidId, TaskId, task_id
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.services.kanban._boards import BoardError
from hermes.services.kanban._read import Request, _open, task_dict
from hermes.store.kanban import KanbanStore
from hermes.store.kanban_workflow import Directory, Goal, ModelPin, Scratch, Start, Workspace, Worktree
from hermes.store.kanban_writes import BoardWriter, KanbanRefused


class Flags:
    """A command line's flags, read by name with their types checked once (argparse's namespace is
    untyped)."""

    def __init__(self, namespace: object) -> None:
        self.namespace = namespace

    def text(self, name: str) -> str | None:
        value = getattr(self.namespace, name, None)
        return value if isinstance(value, str) else None

    def number(self, name: str) -> int | None:
        value = getattr(self.namespace, name, None)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def flag(self, name: str) -> bool:
        return getattr(self.namespace, name, False) is True

    def words(self, name: str) -> list[str]:
        value = getattr(self.namespace, name, None)
        return [w for w in value if isinstance(w, str)] if isinstance(value, list) else []


def _err(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


def _now() -> EpochSeconds:
    return epoch_seconds(time.time())


class Board:
    """The board a command means, open for reading and writing."""

    def __init__(self, store: KanbanStore) -> None:
        self.store = store
        self.writer = BoardWriter(store.db)

    @classmethod
    def open(cls, request: Request) -> Board:
        _, store = _open(request)
        return cls(store)

    def close(self) -> None:
        self.store.close()


def _run(request: Request, verb: Callable[[Board, Flags], int]) -> int:
    """Open the board, run the verb, print a board refusal as `main` does."""
    try:
        board = Board.open(request)
    except BoardError as error:
        return _err(f"kanban: {error}")
    try:
        return verb(board, Flags(request.args))
    except KanbanRefused as error:
        return _err(f"kanban: {error}")
    finally:
        board.close()


def _id(raw: str) -> TaskId:
    try:
        return task_id(raw)
    except InvalidId as error:
        raise KanbanRefused(f"unknown task {raw}") from error


def _bulk(
    ids: Iterable[str], op: Callable[[TaskId], bool], ok: Callable[[str], str], fail: Callable[[str], str]
) -> int:
    """`main`'s bulk loop: one line per id, exit 1 when any failed."""
    failed = False
    for raw in ids:
        try:
            done = op(_id(raw))
        except KanbanRefused:
            done = False
        if done:
            print(ok(raw))
        else:
            failed = True
            print(fail(raw), file=sys.stderr)
    return 1 if failed else 0


# --- create ------------------------------------------------------------------------------------------


def _workspace(value: str | None, branch: str | None) -> Workspace:
    """`--workspace`: scratch | worktree | worktree:<path> | dir:<path> (`main`'s `_parse_workspace_flag`)."""
    text = (value or "").strip()
    if not text or text == "scratch":
        if branch:
            raise ValueError("--branch is only valid with --workspace worktree")
        return Scratch()
    if text == "worktree":
        return Worktree(None, branch)
    for prefix in ("dir:", "worktree:"):
        if text.startswith(prefix):
            path = text[len(prefix) :].strip()
            if not path:
                raise ValueError(f"--workspace {prefix} requires a path after the colon")
            if prefix == "dir:":
                if branch:
                    raise ValueError("--branch is only valid with --workspace worktree")
                return Directory(Path(os.path.expanduser(path)))
            return Worktree(Path(os.path.expanduser(path)), branch)
    raise ValueError(f"unknown --workspace value {value!r}: use scratch, worktree, worktree:<path>, or dir:<path>")


def _branch(value: str | None) -> str | None:
    if value is None:
        return None
    branch = value.strip()
    if not branch:
        raise ValueError("--branch requires a non-empty name")
    if branch.startswith("-"):
        raise ValueError("--branch must not start with '-'")
    if any(ch.isspace() for ch in branch):
        raise ValueError("--branch must not contain whitespace")
    return branch


def duration(value: str | None) -> Seconds | None:
    """`30s` / `5m` / `2h` / `1d` or a whole number of seconds (`main`'s `_parse_duration`)."""
    if value is None or value == "":
        return None
    text = value.strip().lower()
    try:
        return seconds(int(text))
    except ValueError:
        pass
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if not (text and text[-1] in units):
        raise ValueError(f"malformed duration {value!r} (expected 30s, 5m, 2h, 1d, or a number)")
    try:
        return seconds(int(float(text[:-1]) * units[text[-1]]))
    except ValueError as error:
        raise ValueError(f"malformed duration {value!r}") from error


def _skills(names: Sequence[str]) -> list[str] | None:
    """Stripped and deduplicated; a comma-joined name is refused (`main`'s `_normalize_task_skills`)."""
    if not names:
        return None
    cleaned: list[str] = []
    for raw in names:
        name = raw.strip()
        if not name:
            continue
        if "," in name:
            raise KanbanRefused(
                f"skill name cannot contain comma: {name!r} "
                "(pass a list of separate names instead of a comma-joined string)"
            )
        if name not in cleaned:
            cleaned.append(name)
    return cleaned


def _pin(model: str | None, provider: str | None) -> ModelPin | None:
    model, provider = (model or "").strip() or None, (provider or "").strip() or None
    if provider and not model:
        raise KanbanRefused("provider_override requires a model_override")
    return ModelPin(model, provider) if model else None


def _create(board: Board, flags: Flags, profile: str) -> int:
    body, body_file = flags.text("body"), flags.text("body_file")
    if body is not None and body_file is not None:
        return _err("kanban: --body and --body-file are mutually exclusive", 2)
    if body_file is not None:
        try:
            body = sys.stdin.read() if body_file == "-" else Path(body_file).read_text(encoding="utf-8-sig")
        except OSError as error:
            return _err(f"kanban: --body-file: {error}", 2)
    try:
        workspace = _workspace(flags.text("workspace"), _branch(flags.text("branch")))
    except ValueError as error:
        return _err(f"kanban: {error}", 2)
    try:
        max_runtime = duration(flags.text("max_runtime"))
    except ValueError as error:
        return _err(f"kanban: --max-runtime: {error}", 2)
    retries = flags.number("max_retries")
    if retries is not None and retries < 1:
        return _err(f"kanban: --max-retries must be >= 1 (got {retries}); use 1 to trip on the first failure.", 2)
    assignee = flags.text("assignee")
    goal_turns = flags.number("goal_max_turns")
    created = board.writer.create(
        flags.text("title") or "",
        _now(),
        body=body,
        assignee=assignee.strip().lower() if assignee is not None else None,
        created_by=flags.text("created_by") or profile,
        tenant=flags.text("tenant"),
        priority=flags.number("priority") or 0,
        parents=[_id(p) for p in flags.words("parent") if p],
        start=Start.BLOCKED
        if flags.text("initial_status") == "blocked"
        else Start.TRIAGE
        if flags.flag("triage")
        else Start.LAND,
        idempotency_key=flags.text("idempotency_key"),
        max_runtime=max_runtime,
        max_retries=retries,
        skills=_skills(flags.words("skills")),
        workspace=workspace,
        pin=_pin(flags.text("model_override"), flags.text("provider_override")),
        goal=Goal(goal_turns) if flags.flag("goal_mode") else None,
        completion_contract=flags.text("completion_contract"),
    )
    task = board.store.task(created)
    if task is None:
        return _err(f"no such task: {created}")
    if flags.flag("json"):
        print(json.dumps(task_dict(task), indent=2, ensure_ascii=False))
    else:
        print(f"Created {created}  ({task.status}, assignee={task.assignee or '-'})")
    return 0


def create_command(request: Request) -> int:
    """`hermes kanban create`."""
    return _run(request, lambda board, flags: _create(board, flags, request.profile))


# --- one-task verbs ----------------------------------------------------------------------------------


def _comment(board: Board, flags: Flags, profile: str) -> int:
    body = " ".join(flags.words("text")).strip()
    limit = flags.number("max_len")
    if limit is not None:
        if limit < 1:
            return _err("kanban: --max-len must be positive", 2)
        if len(body) > limit:
            suffix = f"\n\n[trimmed to {limit} chars by --max-len]"
            body = body[: max(0, limit - len(suffix))].rstrip() + suffix
    raw = flags.text("task_id") or ""
    board.writer.comment(_id(raw), flags.text("author") or profile, body, _now())
    print(f"Comment added to {raw}")
    return 0


def comment_command(request: Request) -> int:
    """`hermes kanban comment`."""
    return _run(request, lambda board, flags: _comment(board, flags, request.profile))


def _assign(board: Board, flags: Flags) -> int:
    raw, wanted = flags.text("task_id") or "", flags.text("profile") or ""
    profile = None if wanted.lower() in {"none", "-", "null"} else wanted.strip().lower()
    if not board.writer.assign(_id(raw), profile, _now()):
        return _err(f"no such task: {raw}")
    print(f"Assigned {raw} to {profile or '(unassigned)'}")
    return 0


def assign_command(request: Request) -> int:
    """`hermes kanban assign`."""
    return _run(request, _assign)


def _link(board: Board, flags: Flags) -> int:
    parent, child = flags.text("parent_id") or "", flags.text("child_id") or ""
    gated = board.writer.link(_id(parent), _id(child), _now())
    print(f"Linked {parent} -> {child}")
    if gated:
        print(
            f"Note: {child} was ready and is now todo — parent {parent} is not done yet. The ready -> running"
            f" claim re-checks parents, so the child only runs after the parent completes; use"
            f" `hermes kanban unlink {parent} {child}` to run it now."
        )
    return 0


def link_command(request: Request) -> int:
    """`hermes kanban link`."""
    return _run(request, _link)


def _unlink(board: Board, flags: Flags) -> int:
    parent, child = flags.text("parent_id") or "", flags.text("child_id") or ""
    if not board.writer.unlink(_id(parent), _id(child), _now()):
        return _err(f"No such link: {parent} -> {child}")
    print(f"Unlinked {parent} -> {child}")
    return 0


def unlink_command(request: Request) -> int:
    """`hermes kanban unlink`."""
    return _run(request, _unlink)


# --- bulk verbs --------------------------------------------------------------------------------------


def _archive(board: Board, flags: Flags) -> int:
    ids, purge = flags.words("task_ids"), flags.words("purge_ids")
    if ids and purge:
        return _err("choose either task_ids to archive or --rm archived task_ids")
    if not ids and not purge:
        return _err("at least one task_id is required")
    if purge:
        return _bulk(
            purge,
            lambda task: board.writer.delete_archived(task, _now()),
            lambda raw: f"Deleted {raw}",
            lambda raw: f"cannot delete {raw} (must already be archived)",
        )
    return _bulk(
        ids,
        lambda task: board.writer.archive(task, _now()),
        lambda raw: f"Archived {raw}",
        lambda raw: f"cannot archive {raw}",
    )


def archive_command(request: Request) -> int:
    """`hermes kanban archive`."""
    return _run(request, _archive)


def _commented(board: Board, reason: str | None, author: str, prefix: str, op: Callable[[TaskId], bool]):
    """`main` records a reason as a `PREFIX: reason` comment before the move itself."""

    def run(task: TaskId) -> bool:
        if reason:
            board.writer.comment(task, author, f"{prefix}: {reason}", _now())
        return op(task)

    return run


def _unblock(board: Board, flags: Flags, profile: str) -> int:
    if os.environ.get("HERMES_KANBAN_TASK"):
        return _err("kanban unblock is orchestrator-only; workers must hand off their assigned task")
    ids = flags.words("task_ids")
    if not ids:
        return _err("at least one task_id is required")
    raw_reason = flags.text("reason")
    reason = None if raw_reason is None else (raw_reason.strip() or None)
    suffix = f": {reason}" if reason else ""
    op = _commented(board, reason, profile, "UNBLOCK", lambda task: board.writer.unblock(task, _now()))
    return _bulk(
        ids, op, lambda raw: f"Unblocked {raw}{suffix}", lambda raw: f"cannot unblock {raw} (not blocked/scheduled?)"
    )


def unblock_command(request: Request) -> int:
    """`hermes kanban unblock`."""
    return _run(request, lambda board, flags: _unblock(board, flags, request.profile))


def list_settle(store: KanbanStore) -> int:
    """`main`'s `kanban list` runs a cheap promotion pass first, so the list shows tasks whose parents
    finished since the last dispatcher tick as ready."""
    return BoardWriter(store.db).settle(_now())


__all__ = [
    "archive_command",
    "assign_command",
    "comment_command",
    "create_command",
    "duration",
    "link_command",
    "list_settle",
    "unblock_command",
    "unlink_command",
]
