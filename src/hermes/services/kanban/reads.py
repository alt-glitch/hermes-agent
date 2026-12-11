"""`hermes kanban stats`, `assignees` and `log`: what a board holds, who works on it, what a worker printed,
as `main` prints them (`hermes_cli/kanban.py` `_cmd_stats`, `_cmd_assignees`, `_cmd_log`)."""

import contextlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

from hermes.core.json import JsonObject
from hermes.services.kanban.listing import Request
from hermes.services.kanban.verbs import Board, Flags, _err, _run
from hermes.store.kanban import TaskStatus

# `main`'s default workflow columns, in board order (archived is not a column).
COLUMNS = ("triage", "todo", "scheduled", "ready", "running", "blocked", "review", "done")


def _counts(text: dict[str, int], empty: str = "") -> str:
    return ", ".join(f"{k}={v}" for k, v in sorted(text.items())) or empty


def _by_assignee(board: Board) -> dict[str, dict[str, int]]:
    """`{assignee: {status: n}}` over live (not archived) tasks."""
    out: dict[str, dict[str, int]] = {}
    for task in board.store.tasks():
        if task.assignee is not None:
            row = out.setdefault(task.assignee, {})
            row[task.status] = row.get(task.status, 0) + 1
    return {who: dict(sorted(row.items())) for who, row in sorted(out.items())}


def _stats(board: Board, flags: Flags) -> int:
    tasks = board.store.tasks()
    by_status = dict(sorted(Counter(t.status for t in tasks).items()))
    ready = [t.created_at for t in tasks if t.status == TaskStatus.READY and t.created_at is not None]
    now = int(time.time())
    oldest = now - min(ready) if ready else None
    by_assignee = _by_assignee(board)
    if flags.flag("json"):
        document: JsonObject = {
            "by_status": dict(by_status),
            "by_assignee": {k: dict(v) for k, v in by_assignee.items()},
            "oldest_ready_age_seconds": oldest,
            "now": now,
        }
        print(json.dumps(document, indent=2, ensure_ascii=False))
        return 0
    print("By status:")
    for column in COLUMNS:
        print(f"  {column:8s}  {by_status.get(column, 0)}")
    if by_assignee:
        print("\nBy assignee:")
        for who, counts in sorted(by_assignee.items()):
            print(f"  {who:20s}  {_counts(counts)}")
    if oldest is not None:
        print(f"\nOldest ready task age: {int(oldest)}s")
    return 0


def stats_command(request: Request) -> int:
    """`hermes kanban stats`."""
    return _run(request, _stats)


def _on_disk(root: Path) -> set[str]:
    """Profiles with a `config.yaml`, plus the implicit `default` (`main`'s `list_profiles_on_disk`)."""
    names = {"default"} if root.exists() else set()
    with contextlib.suppress(OSError):
        names |= {e.name for e in (root / "profiles").iterdir() if e.is_dir() and (e / "config.yaml").is_file()}
    return names


def _assignees(board: Board, flags: Flags, request: Request) -> int:
    disk = _on_disk(request.root)
    counts = _by_assignee(board)
    rows = [{"name": n, "on_disk": n in disk, "counts": counts.get(n, {})} for n in sorted(disk | set(counts))]
    if flags.flag("json"):
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("(no assignees — create a profile with `hermes -p <name> setup`)")
        return 0
    print(f"{'NAME':20s}  {'ON DISK':8s}  COUNTS")
    for name in sorted(disk | set(counts)):
        shown = _counts(counts.get(name, {}), "(idle)")
        print(f"{name:20s}  {'yes' if name in disk else 'no':8s}  {shown}")
    return 0


def assignees_command(request: Request) -> int:
    """`hermes kanban assignees`."""
    return _run(request, lambda board, flags: _assignees(board, flags, request))


def tail_bytes(path: Path, limit: int | None) -> str | None:
    """The log's text (its last `limit` bytes, from the first whole line in them); None when missing."""
    if not path.exists():
        return None
    try:
        if limit is None:
            return path.read_text(encoding="utf-8-sig", errors="replace")
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > limit:
                handle.seek(size - limit)
                start = handle.tell()
                if not handle.readline().endswith(b"\n") and handle.tell() >= size:
                    handle.seek(start)  # no newline in the window: keep all of it
            return handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None


def log_command(request: Request) -> int:
    """`hermes kanban log` (`main` reads it without opening the board)."""
    flags = Flags(request.args)
    raw = flags.text("task_id") or ""
    boards = request.boards
    slug = boards.current(request.board)
    text = tail_bytes(boards.logs(slug, explicit=request.board is not None) / f"{raw}.log", flags.number("tail"))
    if text is None:
        return _err(f"(no log for {raw} — task may not have spawned yet)")
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return 0


__all__ = ["assignees_command", "log_command", "stats_command"]
