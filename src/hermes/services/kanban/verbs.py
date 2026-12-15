"""The `hermes kanban` verbs that change a board, with `main`'s screens and exit codes.

Each verb reads its flags once (`Flags`), opens the board the command means, makes one write per task
through `hermes.store.kanban_writes.BoardWriter`, and prints what `main` prints. A refusal the board
gives (`KanbanRefused`) is printed as `main` prints its `ValueError`s: `kanban: <message>` on stderr,
exit 1; a flag `main` refuses before touching the board exits 2.
"""

import json
import os
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import assert_never

from hermes.core.ids import InvalidId, TaskId, task_id
from hermes.core.units import EpochSeconds, Seconds, epoch_seconds, seconds
from hermes.kanban import acceptance, attachments, cleanup
from hermes.kanban.boards import Board as BoardEntry
from hermes.kanban.boards import BoardError
from hermes.kanban.tasks import completion_contract, model_pin, owner, resolve_workspace, skill_names
from hermes.kanban.workers import still_running, terminate
from hermes.services.kanban.listing import Request, _open, task_dict
from hermes.store.kanban import KanbanStore, TaskStatus
from hermes.store.kanban_workflow import Directory, Goal, Scratch, Start, Workspace, Worktree
from hermes.store.kanban_writes import BoardWriter, KanbanRefused, Verdict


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

    def __init__(self, entry: BoardEntry, store: KanbanStore) -> None:
        self.entry = entry
        self.store = store
        self.writer = BoardWriter(store.db)

    @classmethod
    def open(cls, request: Request) -> Board:
        slug, store = _open(request)
        try:
            board = cls(request.boards.board(slug), store)
            env = request.boards.environ
            if env.get("HERMES_KANBAN_TASK") and (
                env.get("HERMES_CRON_SESSION") or env.get("HERMES_DELEGATED_CHILD_CONTEXT")
            ):
                raise KanbanRefused("an inherited session cannot act as a worker")
            claim = owner(store, env, _now())
            if claim:
                if env.get("HERMES_KANBAN_BOARD", slug) != slug:
                    raise KanbanRefused("worker may only open the assigned board")
                board.writer = BoardWriter(store.db, holder=claim)
            return board
        except BaseException:
            store.close()
            raise

    def scoped(self, raw: str) -> None:
        """Fence worker actions to the run on the assigned card."""
        if (claim := self.writer.holder) and claim.task != raw:
            raise KanbanRefused(f"worker is scoped to task {claim.task}; refusing to mutate {raw}")

    def close(self) -> None:
        self.store.close()


def _run(request: Request, verb: Callable[[Board, Flags], int]) -> int:
    """Open the board, run the verb, print a board refusal as `main` does."""
    try:
        board = Board.open(request)
    except (BoardError, KanbanRefused, InvalidId) as error:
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


def _workspace(value: str | None, branch: str | None) -> Workspace | None:
    """`--workspace`: scratch | worktree | worktree:<path> | dir:<path> (`main`'s `_parse_workspace_flag`)."""
    text = (value or "").strip()
    if not text or text == "scratch":
        if branch:
            raise ValueError("--branch is only valid with --workspace worktree")
        return Scratch() if text else None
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


NO_GATEWAY = (
    "No gateway is running — the task will sit in 'ready' until you start it. Run:\n    hermes gateway start\n"
    "The gateway hosts an embedded dispatcher (tick interval 60s by default); your task will be picked up on"
    " the next tick after the gateway comes up."
)


def gateway_running(home: Path) -> bool:
    """A gateway serves this home: `gateway_state.json` says running and its pid exists. Unreadable state
    counts as not running; a pid owned by another user counts as running."""
    try:
        state = json.loads((home / "gateway_state.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return False
    pid = state.get("pid") if isinstance(state, dict) else None
    if not isinstance(state, dict) or state.get("gateway_state") != "running" or not isinstance(pid, int):
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _create(board: Board, flags: Flags, profile: str, home: Path) -> int:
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
    # `main`'s create checks the contract first, then the model pin, and the skills last.
    contract = completion_contract(flags.text("completion_contract"))
    pin = model_pin(flags.text("model_override"), flags.text("provider_override"))
    workspace, project = resolve_workspace(home, board.entry, workspace, flags.text("project"))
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
        skills=skill_names(flags.words("skills")),
        workspace=workspace,
        project=project,
        pin=pin,
        goal=Goal(goal_turns) if flags.flag("goal_mode") else None,
        turn_budget=None if flags.flag("goal_mode") else goal_turns,
        completion_contract=contract,
    )
    task = board.store.task(created)
    if task is None:
        return _err(f"no such task: {created}")
    if flags.flag("json"):
        print(json.dumps(task_dict(task), indent=2, ensure_ascii=False))
    else:
        print(f"Created {created}  ({task.status}, assignee={task.assignee or '-'})")
        # Only a ready, assigned task waits on a dispatcher; `main` warns on stderr when none will come.
        if task.status == TaskStatus.READY and task.assignee and not gateway_running(home):
            print(f"\n⚠  {NO_GATEWAY}", file=sys.stderr)
    return 0


def create_command(request: Request, home: Path) -> int:
    """`hermes kanban create` (`home`: the profile home whose gateway would dispatch the task)."""
    return _run(request, lambda board, flags: _create(board, flags, request.profile, home))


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
    board.scoped(raw)
    board.writer.comment(_id(raw), flags.text("author") or profile, body, _now())
    print(f"Comment added to {raw}")
    return 0


def comment_command(request: Request) -> int:
    """`hermes kanban comment`."""
    return _run(request, lambda board, flags: _comment(board, flags, request.profile))


def _assign(board: Board, flags: Flags) -> int:
    raw, wanted = flags.text("task_id") or "", flags.text("profile") or ""
    profile = None if wanted.lower() in {"none", "-", "null"} else wanted.strip().lower()
    board.scoped(raw)
    if not board.writer.assign(_id(raw), profile, _now()):
        return _err(f"no such task: {raw}")
    print(f"Assigned {raw} to {wanted if profile else '(unassigned)'}")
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


def _archive(board: Board, flags: Flags, request: Request) -> int:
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
    def archive(task: TaskId) -> bool:
        board.scoped(task)
        current = board.store.task(task)
        if current is None:
            return False
        writer = BoardWriter(board.store.db, expected=current, holder=board.writer.holder)
        if not writer.archive(task, _now()):
            return False
        if current.status == TaskStatus.RUNNING:
            terminate(current.worker_pid, current.claim_lock, current.worker_started_at)
        cleanup.after_handoff(
            request.boards, board.entry.slug, board.store, explicit=request.board is not None, task=task,
        )
        return True

    return _bulk(
        ids,
        archive,
        lambda raw: f"Archived {raw}",
        lambda raw: f"cannot archive {raw}",
    )


def archive_command(request: Request) -> int:
    """`hermes kanban archive`."""
    return _run(request, lambda board, flags: _archive(board, flags, request))


def _commented(board: Board, reason: str | None, author: str, prefix: str, op: Callable[[TaskId], bool]):
    """`main` records a reason as a `PREFIX: reason` comment before the move itself."""

    def run(task: TaskId) -> bool:
        if reason:
            board.writer.comment(task, author, f"{prefix}: {reason}", _now())
        return op(task)

    return run


def _unblock(board: Board, flags: Flags, profile: str) -> int:
    if board.writer.holder:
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


def _metadata(raw: str | None) -> dict[str, object] | None:
    if not raw:
        return None
    try:
        found = json.loads(raw)
    except ValueError as error:
        raise ValueError(f"kanban: --metadata: {error}") from error
    if not isinstance(found, dict):
        raise ValueError("kanban: --metadata: must be a JSON object")
    return {str(k): v for k, v in found.items()}


class _Incomplete(Exception):
    """Unwind staged files before reporting a failed manual completion."""

    def __init__(self, verdict: Verdict) -> None:
        self.verdict = verdict


def _complete(board: Board, flags: Flags, request: Request) -> int:
    ids = flags.words("task_ids")
    if not ids:
        return _err("at least one task_id is required")
    result, summary, raw_meta = flags.text("result"), flags.text("summary"), flags.text("metadata")
    if len(ids) > 1 and (summary or raw_meta):
        return _err(
            "kanban: --summary / --metadata are per-task and can't be used with multiple ids (would apply the same"
            " handoff to every task). Complete tasks one at a time, or drop the flags for the bulk close.",
            2,
        )
    try:
        metadata = _metadata(raw_meta)
    except ValueError as error:
        return _err(str(error), 2)
    failure: dict[str, str] = {}

    def op(task: TaskId) -> bool:
        board.scoped(task)
        current = board.store.task(task)
        if current is None:
            return False
        try:
            writer = acceptance.prepare(board.writer, current, metadata, request.home, request.boards.environ)
            explicit = request.board is not None
            with attachments.handoff(
                request.boards, board.entry.slug, current, explicit=explicit, metadata=metadata, summary=summary,
                result=result,
            ) as (handoff, uploads):
                if claim := writer.holder:
                    writer.complete(claim, result, summary, _now(), handoff, uploads=uploads)
                else:
                    outcome = writer.complete_by_hand(
                        task, _now(), result=result, summary=summary, metadata=handoff, uploads=uploads,
                        worker_alive=still_running, force=flags.flag("force"),
                    )
                    if outcome != Verdict.DONE:
                        raise _Incomplete(outcome)
            cleanup.after_handoff(request.boards, board.entry.slug, board.store, explicit=explicit, task=task)
            return True
        except _Incomplete as incomplete:
            verdict = incomplete.verdict
        except KanbanRefused as error:
            failure[task] = f"cannot complete {task}: {error}"
            return False
        failure[task] = f"cannot complete {task} (unknown id or terminal state)"
        match verdict:
            case Verdict.DONE:
                return True
            case Verdict.REFUSED:
                return False
            case Verdict.PARENTS_OPEN:
                detail = ", ".join(f"{parent} ({status})" for parent, status in board.writer.open_parents(task))
                failure[task] = (
                    f"cannot complete {task}: unsatisfied parent dependencies: {detail}; complete the parents first,"
                    f" or `hermes kanban unlink <parent> {task}`."
                )
            case Verdict.EMPTY:
                failure[task] = (
                    f"cannot complete {task}: completion blocked: {task} has no result or summary evidence. Pass"
                    " --result/--summary describing what was done (an empty completion is not evidence)."
                )
            case Verdict.LIVE:
                failure[task] = (
                    f"cannot complete {task}: a live worker is running it. Wait for the worker, `hermes kanban"
                    f" reclaim {task}` to release it, or re-run with --force to close its run and complete anyway."
                )
            case _:
                assert_never(verdict)
        return False

    return _bulk(
        ids,
        op,
        lambda raw: f"Completed {raw}",
        lambda raw: failure.get(raw, f"cannot complete {raw} (unknown id or terminal state)"),
    )


def complete_command(request: Request) -> int:
    """`hermes kanban complete`."""
    return _run(request, lambda board, flags: _complete(board, flags, request))


def _block(board: Board, flags: Flags, profile: str) -> int:
    reason = " ".join(flags.words("reason")).strip() or None
    kind = flags.text("kind")
    ids = [flags.text("task_id") or "", *flags.words("ids")]
    suffix = f": {reason}" if reason else ""

    def ok(raw: str) -> str:
        landed = board.store.task(raw)
        where = landed.status if landed else TaskStatus.BLOCKED
        if where == TaskStatus.TODO:
            return f"{raw} → todo (dependency wait){suffix}"
        if kind == "dependency" and where == TaskStatus.BLOCKED:
            return f"Blocked {raw} as needs_input (no open parent to wait on){suffix}"
        if where == TaskStatus.TRIAGE:
            asked = landed.block_kind if landed else kind
            verdict = "needs a human decision" if asked == "needs_input" else "orchestration attention needed"
            return f"{raw} → triage (unblock loop detected — {verdict}){suffix}"
        return f"Blocked {raw}{suffix}"

    def block(task: TaskId) -> bool:
        board.scoped(task)
        return board.writer.block_by_hand(task, reason, kind, _now())

    return _bulk(ids, _commented(board, reason, profile, "BLOCKED", block), ok, lambda raw: f"cannot block {raw}")


def block_command(request: Request) -> int:
    """`hermes kanban block`."""
    return _run(request, lambda board, flags: _block(board, flags, request.profile))


def _reclaim(board: Board, flags: Flags) -> int:
    raw = flags.text("task_id") or ""
    board.scoped(raw)
    task = _id(raw)
    found = board.store.task(task)
    report = terminate(found.worker_pid, found.claim_lock, found.worker_started_at) if found else None
    writer = BoardWriter(board.store.db, expected=found, holder=board.writer.holder)
    if not writer.reclaim(task, flags.text("reason"), _now(), report):
        return _err(f"cannot reclaim {raw} (not running or unknown id)")
    print(f"Reclaimed {raw}")
    return 0


def reclaim_command(request: Request) -> int:
    """`hermes kanban reclaim`."""
    return _run(request, _reclaim)


def _reassign(board: Board, flags: Flags) -> int:
    raw, wanted = flags.text("task_id") or "", flags.text("profile") or ""
    profile = None if wanted.lower() in {"none", "-", "null"} else wanted.strip().lower()
    board.scoped(raw)
    task, reclaim = _id(raw), flags.flag("reclaim")
    if reclaim:
        found = board.store.task(task)
        if found is not None and found.status == TaskStatus.RUNNING:
            report = terminate(found.worker_pid, found.claim_lock, found.worker_started_at)
            BoardWriter(board.store.db, expected=found, holder=board.writer.holder).reclaim(
                task, flags.text("reason") or "reassign", _now(), report
            )
    try:
        done = board.writer.assign(task, profile, _now())
    except KanbanRefused:
        done = False
    if not done:
        return _err(f"cannot reassign {raw} (unknown id, or still running — pass --reclaim to release first)")
    print(f"Reassigned {raw} to {wanted if profile else '(unassigned)'}" + (" (claim reclaimed)" if reclaim else ""))
    return 0


def reassign_command(request: Request) -> int:
    """`hermes kanban reassign`."""
    return _run(request, _reassign)


RUN_FIELDS = (
    "id",
    "profile",
    "status",
    "outcome",
    "started_at",
    "ended_at",
    "summary",
    "error",
    "metadata",
    "worker_pid",
    "step_key",
)


def _fmt_ts(stamp: int | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)) if stamp else ""


def _runs(board: Board, flags: Flags) -> int:
    kind, name = flags.text("state_type"), flags.text("state_name")
    if (kind is None) != (name is None):
        return _err("kanban runs: pass both --state-type and --state-name, or omit both", 2)
    if kind is not None and kind not in ("status", "outcome"):
        raise KanbanRefused("state_type must be 'status' or 'outcome'")
    raw = flags.text("task_id") or ""
    runs = sorted(board.store.runs(_id(raw)), key=lambda r: (r.started_at, r.id))
    if kind is not None:
        runs = [r for r in runs if (r.status if kind == "status" else r.outcome) == name]
    if flags.flag("json"):
        print(json.dumps([{f: getattr(r, f) for f in RUN_FIELDS} for r in runs], indent=2, ensure_ascii=False))
        return 0
    if not runs:
        print(f"(no runs yet for {raw})")
        return 0
    print(f"{'#':3s}  {'OUTCOME':12s}  {'PROFILE':16s}  {'ELAPSED':>8s}  STARTED")
    for number, run in enumerate(runs, 1):
        elapsed = max(0, (run.ended_at or int(time.time())) - run.started_at)
        shown = f"{elapsed}s" if elapsed < 60 else f"{elapsed // 60}m" if elapsed < 3600 else f"{elapsed / 3600:.1f}h"
        outcome = run.outcome or ("(running)" if not run.ended_at else run.status)
        print(f"{number:3d}  {outcome:12s}  {(run.profile or '-'):16s}  {shown:>8s}  {_fmt_ts(run.started_at)}")
        if run.summary:
            print(f"     → {run.summary.splitlines()[0][:100]}")
        if run.error:
            print(f"     ✖ {run.error[:100]}")
    return 0


def runs_command(request: Request) -> int:
    """`hermes kanban runs`."""
    return _run(request, _runs)


def list_settle(store: KanbanStore) -> int:
    """`main`'s `kanban list` runs a cheap promotion pass first, so the list shows tasks whose parents
    finished since the last dispatcher tick as ready."""
    return BoardWriter(store.db).settle(_now())


__all__ = [
    "archive_command",
    "assign_command",
    "block_command",
    "comment_command",
    "complete_command",
    "create_command",
    "duration",
    "link_command",
    "list_settle",
    "reassign_command",
    "reclaim_command",
    "runs_command",
    "unblock_command",
    "unlink_command",
]
