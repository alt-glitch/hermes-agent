"""`hermes kanban gc` and `hermes kanban repair`: a board's upkeep, `main`'s screens and exit codes.

`gc` removes what finished work leaves behind: the scratch workspaces of archived tasks (only a directory
strictly inside a managed `workspaces/` root, both as resolved and as spelled, and never one another live
task on any board still uses), their git worktrees when clean and fully pushed (the auto-made `wt/<id>`
branch with them), events of finished tasks past a retention window, and old worker logs. Anything in doubt
is kept: a deleted workspace cannot be had back.

`repair` checks the board's file and rebuilds damaged indexes after copying the file aside; any other damage
is reported and left alone (`hermes.store.kanban_writes.check_board_file`).
"""

import contextlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import assert_never

from hermes.core.ids import task_id
from hermes.core.units import epoch_seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban.boards import DEFAULT, BoardError, Boards, slug_of
from hermes.services.kanban.listing import Request
from hermes.services.kanban.verbs import Board, Flags, _run
from hermes.store.kanban_details import live_workspaces, live_workspaces_in
from hermes.store.kanban_writes import (
    Corrupt,
    Healthy,
    Missing,
    Repaired,
    check_board_file,
    note_cleanup_deferred,
    prune_events,
)

DAY = 24 * 3600


def _lexical(path: Path) -> Path:
    return Path(os.path.normpath(os.path.abspath(path)))


def managed_scratch(boards: Boards, path: Path) -> bool:
    """`path` is strictly inside a managed scratch root (`HERMES_KANBAN_WORKSPACES_ROOT`,
    `<root>/kanban/workspaces`, `<root>/kanban/boards/<slug>/workspaces`) both resolved and as spelled: a root
    that is itself a link to a broad directory must not make everything under the link target deletable."""
    try:
        real, spelled = path.resolve(), _lexical(path)
    except OSError:
        return False
    roots: list[tuple[Path, Path, tuple[str, ...]]] = []
    pinned = boards.environ.get("HERMES_KANBAN_WORKSPACES_ROOT", "").strip()
    if pinned:
        override = Path(pinned).expanduser()
        roots.append((override.parent, override.parent.resolve(), (override.name,)))
    home = boards.root
    roots.append((home, home.resolve(), ("kanban", "workspaces")))
    shelf = home / "kanban" / "boards"
    for entry in sorted(shelf.resolve().iterdir()) if shelf.is_dir() else ():
        if entry.is_dir():
            roots.append((home, home.resolve(), ("kanban", "boards", entry.name, "workspaces")))
    for anchor, anchor_real, parts in roots:
        root = anchor.joinpath(*parts)
        spellings = (_lexical(root), _lexical(anchor_real.joinpath(*parts)))
        resolved = root.resolve()
        if (
            real != resolved
            and real.is_relative_to(resolved)
            and any(spelled != s and spelled.is_relative_to(s) for s in spellings)
        ):
            return True
    return False


def _key(path: str | Path) -> Path | None:
    try:
        return Path(path).expanduser().resolve()
    except OSError:
        return None


def in_use(board: Board, boards: Boards, task: str, path: str | Path) -> str | None:
    """Why `path` must be kept: `shared` (a live task here or on another board uses it), `unknown` (that could
    not be read), or None."""
    key = _key(path)
    if key is None:
        return "unknown"
    if any(_key(other) == key for other in live_workspaces(board.store, task_id(task))):
        return "shared"
    own = _key(board.store.db.path)
    files = [boards.root / "kanban.db"]
    shelf = boards.root / "kanban" / "boards"
    files += [d / "kanban.db" for d in shelf.iterdir() if d.is_dir()] if shelf.is_dir() else []
    seen: set[Path] = set()
    for file in files:
        resolved = _key(file)
        if not file.is_file() or resolved is None or resolved == own or resolved in seen:
            continue
        seen.add(resolved)
        try:
            if any(_key(other) == key for other in live_workspaces_in(file)):
                return "shared"
        except sqlite3.Error, OSError:
            return "unknown"
    return None


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL
        )
    except OSError, subprocess.SubprocessError:
        return None


def _out(cwd: Path, *args: str) -> str | None:
    done = _git(cwd, *args)
    return done.stdout.strip() if done is not None and done.returncode == 0 else None


def linked_worktree(path: Path) -> bool:
    """A linked worktree (its git dir is not the common one)."""
    found = _out(path, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir")
    lines = found.splitlines() if found else []
    return len(lines) == 2 and Path(lines[0]).resolve() != Path(lines[1]).resolve()


def remove_worktree(task: str, path: Path, branch: str | None) -> None:
    """Remove a finished task's linked worktree when it holds no work: clean, and every commit on a remote
    branch (a repository with no remote keeps it). The auto-made `wt/<task>` branch goes with it."""
    common = _out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common is None or Path(common).name != ".git":
        return  # not a linked worktree of a plain repository: never guess
    repo = Path(common).parent
    if path.resolve() == repo.resolve():
        return
    status = _git(path, "status", "--porcelain", "--untracked-files=normal")
    if status is None or status.returncode != 0 or status.stdout.strip():
        return
    remotes = _out(path, "for-each-ref", "--format=%(refname)", "refs/remotes")
    if not remotes:
        return
    unpushed = _out(path, "log", "--no-show-signature", "--oneline", "HEAD", "--not", "--remotes")
    if unpushed is None or unpushed:
        return
    done = _git(repo, "worktree", "remove", str(path))
    if done is None or done.returncode != 0:
        return
    name = (branch or "").strip() or f"wt/{task}"
    if name.startswith("wt/"):
        _git(repo, "branch", "-D", name)


def _workspaces(board: Board, request: Request, scratch_root: Path) -> int:
    removed = 0
    now = epoch_seconds(time.time())
    for task in board.store.tasks(status="archived"):
        ident = task_id(task.id)
        if task.workspace_kind == "worktree":
            place = Path(task.workspace_path).expanduser() if task.workspace_path else None
            if place is None or not place.is_dir():
                continue
            if linked_worktree(place) and (why := in_use(board, request.boards, task.id, task.workspace_path or "")):
                note_cleanup_deferred(board.store.db, ident, Path(task.workspace_path or ""), why, now)
                continue
            remove_worktree(task.id, place, task.branch_name)
            removed += 0 if place.is_dir() else 1
            continue
        if task.workspace_kind != "scratch":
            continue
        path = Path(task.workspace_path or (scratch_root / task.id))
        if not path.is_dir() or path.is_symlink() or not managed_scratch(request.boards, path):
            continue
        if why := in_use(board, request.boards, task.id, path):
            note_cleanup_deferred(board.store.db, ident, path, why, now)
            continue
        shutil.rmtree(path, ignore_errors=True)
        removed += 0 if path.exists() else 1
    return removed


def _old_files(directory: Path, cutoff: float) -> int:
    removed = 0
    for path in directory.glob("*") if directory.is_dir() else ():
        try:
            info = path.stat()
            if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def _slug(request: Request) -> tuple[str, bool]:
    chosen = slug_of(request.board)
    return request.boards.current(chosen), chosen is not None


def _gc(board: Board, flags: Flags, request: Request) -> int:
    event_days, log_days = flags.number("event_retention_days") or 0, flags.number("log_retention_days") or 0
    if event_days < 0 or log_days < 0:
        print("kanban gc: retention days must be >= 0 (0 disables that sweep)", file=sys.stderr)
        return 2
    slug, explicit = _slug(request)
    workspaces = _workspaces(board, request, request.boards.workspaces(slug, explicit=explicit))
    now = time.time()
    events = (
        prune_events(board.store.db, epoch_seconds(now - event_days * DAY), epoch_seconds(now)) if event_days else 0
    )
    logs = _old_files(request.boards.logs(slug, explicit=explicit), now - log_days * DAY) if log_days else 0
    print(f"GC complete: {workspaces} workspace(s), {events} event row(s), {logs} log file(s) removed")
    return 0


def gc_command(ctx: Invocation) -> int:
    """`hermes kanban gc`."""
    request = _request(ctx)
    return _run(request, lambda board, flags: _gc(board, flags, request))


class NoBoard(Exception):
    """`--board` names a board that does not exist (`main` says so before running any verb)."""


def _database(request: Request) -> Path:
    chosen = slug_of(request.board)
    if chosen is not None and chosen != DEFAULT and not request.boards.exists(chosen):
        raise NoBoard(
            f"kanban: board {chosen!r} does not exist. Create it with `hermes kanban boards create {chosen}`."
        )
    return request.boards.database(request.boards.current(chosen), explicit=chosen is not None)


def _say(line: str) -> None:
    print(line, file=sys.stderr)


def repair_command(ctx: Invocation) -> int:
    """`hermes kanban repair` (exit 0 when healthy, repaired or absent; 1 while still damaged)."""
    request = _request(ctx)
    try:
        path = _database(request)
    except BoardError as error:
        print(f"kanban: {error}", file=sys.stderr)
        return 2
    except NoBoard as error:
        print(error, file=sys.stderr)
        return 1
    with contextlib.suppress(OSError):
        path = path.resolve()
    try:
        checked = check_board_file(path)
    except (sqlite3.Error, OSError) as error:
        print(f"kanban repair: {error}", file=sys.stderr)
        return 1
    if Flags(request.args).flag("json"):
        status, messages, after, backup, reindexed = "missing", (), (), None, ()
        match checked:
            case Missing():
                pass
            case Healthy(messages=messages):
                status = "ok"
            case Repaired(messages=messages, after=after, reindexed=reindexed, backup=backup):
                status = "repaired"
            case Corrupt(messages=messages, after=after, reindexed=reindexed, backup=backup):
                status = "corrupt"
            case _:
                assert_never(checked)
        report = {
            "status": status,
            "db_path": str(path),
            "messages": list(messages),
            "post_repair_messages": list(after),
            "backup_path": str(backup) if backup else None,
            "reindexed": list(reindexed),
        }
        print(json.dumps(report, indent=2, ensure_ascii=True))
        return 1 if status == "corrupt" else 0
    match checked:
        case Missing():
            print(f"No kanban DB at {path} — nothing to repair.")
            return 0
        case Healthy():
            print(f"{path}: integrity_check ok — no repair needed.")
            return 0
        case Repaired(reindexed=reindexed, backup=backup):
            print(f"{path}: repaired.\n  reindexed: {', '.join(reindexed)}")
            if backup:
                print(f"  pre-repair backup: {backup}")
            print("  integrity_check now ok.")
            return 0
        case Corrupt(messages=messages, after=after, reindexed=reindexed, backup=backup):
            _say(f"{path}: CORRUPT.")
            for line in messages[:10]:
                _say(f"  {line}")
            if reindexed:
                _say(f"  REINDEX ({', '.join(reindexed)}) attempted but integrity_check is still failing:")
                for line in after[:10]:
                    _say(f"    {line}")
            else:
                _say("  Not an index-only failure — automatic REINDEX repair does not apply (fail-closed).")
            if backup:
                _say(f"  corrupt copy quarantined at: {backup}")
            _say(
                '  Recover manually (copy kanban.db aside FIRST, then run `sqlite3 <copy> ".recover"` into a fresh'
                " file — never against the live path, a WAL-reset-vulnerable sqlite3 CLI can corrupt it further) or"
                " move the file aside to start a new board."
            )
            return 1
        case _:
            assert_never(checked)


__all__ = ["gc_command", "in_use", "linked_worktree", "managed_scratch", "remove_worktree", "repair_command"]
