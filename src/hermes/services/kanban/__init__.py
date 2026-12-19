"""`hermes kanban` and `hermes project`: boards shared by every profile, read and changed through
`hermes.store.kanban` and `hermes.store.projects` (the stores lead's), never a second store.

Board identity, moves and worker identity live in `hermes.kanban`.

- ``listing``: `kanban list`, `kanban stats`, `kanban boards list`, as `main` prints them.
- ``verbs``: the verbs that change a board (`create`, `comment`, `assign`, `link`, `unlink`, `archive`,
  `unblock`, `complete`, `block`, `reclaim`, `reassign`), `main`'s screens and exit codes.
- ``board_verbs``: `kanban boards create|rm|switch|show|rename|set-default-workdir`.
- ``dispatch``: a dispatcher pass. ``worker``: the detached session for an adopted task.
"""

import contextlib
import sqlite3
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from hermes.core.config.store import Unreadable
from hermes.kanban.boards import BoardError, Boards
from hermes.services.kanban import (
    board_verbs,
    cards,
    diagnostics,
    lifecycle,
    maintenance,
    notify,
    swarm,
    transfer,
    verbs,
)
from hermes.services.kanban.daemon import command as daemon_command
from hermes.services.kanban.dispatch import command as dispatch_command
from hermes.services.kanban.listing import Request, list_boards, list_tasks, request_of, stats
from hermes.services.kanban.stream import command as watch_command
from hermes.services.kanban.triage import command as specify_command
from hermes.store import StoreError

if TYPE_CHECKING:
    from argparse import Namespace
    from collections.abc import Mapping
    from pathlib import Path

    from hermes.core.home import Home


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> Namespace: ...


def _command(verb: Callable[[Request], int], *, look: bool = False) -> Callable[[Invocation], int]:
    """Resolve the board under the same lock that protects an archive or rename. *look*: the verb only
    reads; it takes no lock and reads a private copy of the board, so nothing is written into the home
    (a board renamed under it reads as missing, as after the rename)."""
    def command(ctx: Invocation) -> int:
        profile = ctx.environ.get("HERMES_PROFILE") or ctx.home.profile.name
        request = request_of(ctx.home, ctx.environ, ctx.args, profile, look=look)
        try:
            with contextlib.nullcontext() if look else request.boards.lock():
                return verb(request)
        except (OSError, sqlite3.Error, StoreError, BoardError, Unreadable) as error:
            print(f"kanban: {error}", file=sys.stderr)
            return 1

    return command


def point_board_at(data_root: Path, environ: Mapping[str, str], board: str, workdir: str) -> bool:
    """Bind a live board to a project directory when possible."""
    boards = Boards.at(data_root, environ)
    try:
        with boards.lock():
            boards.write_meta(boards.resolve(board), {"default_workdir": workdir})
    except (BoardError, OSError):
        return False
    return True


decompose_command = specify_command
tail_command = watch_command
init_command = _command(cards.action(cards.init))
assignees_command = _command(cards.action(cards.assignees), look=True)
show_command = _command(cards.action(cards.show), look=True)
context_command = _command(cards.action(cards.show), look=True)
log_command = _command(cards.action(cards.log), look=True)
notify_command = _command(cards.action(notify.command))
attach_command = _command(cards.action(cards.files))
attachments_command = _command(cards.action(cards.files))
attach_rm_command = _command(cards.action(cards.files))
claim_command = _command(cards.action(lifecycle.claim))
heartbeat_command = _command(cards.action(lifecycle.heartbeat))
edit_command = _command(cards.action(lifecycle.edit))
set_model_command = _command(cards.action(lifecycle.edit))
request_review_command = _command(cards.action(lifecycle.review))
request_changes_command = _command(cards.action(lifecycle.review))
reopen_review_command = _command(cards.action(lifecycle.reopen))
schedule_command = _command(cards.action(lifecycle.schedule))
promote_command = _command(cards.action(lifecycle.promote))
list_command = _command(lambda request: list_tasks(request, print), look=True)
stats_command = _command(lambda request: stats(request, print), look=True)
swarm_command = _command(cards.action(swarm.command))
boards_list_command = _command(lambda request: list_boards(request, print), look=True)
boards_create_command = _command(board_verbs.create_command)
boards_export_command = _command(transfer.export_command)
boards_import_command = _command(transfer.import_command)
boards_rm_command = _command(board_verbs.rm_command)
boards_switch_command = _command(board_verbs.switch_command)
boards_show_command = _command(board_verbs.show_command)
boards_rename_command = _command(board_verbs.rename_command)
boards_set_default_workdir_command = _command(board_verbs.set_default_workdir_command)


def create_command(ctx: Invocation) -> int:
    return _command(lambda request: verbs.create_command(request, ctx.home.path))(ctx)


comment_command = _command(verbs.comment_command)
assign_command = _command(verbs.assign_command)
link_command = _command(verbs.link_command)
unlink_command = _command(verbs.unlink_command)
archive_command = _command(verbs.archive_command)
unblock_command = _command(verbs.unblock_command)
complete_command = _command(verbs.complete_command)
block_command = _command(verbs.block_command)
reclaim_command = _command(verbs.reclaim_command)
repair_command = _command(maintenance.repair_command)
gc_command = _command(maintenance.gc_command)
diagnostics_command = _command(diagnostics.command, look=True)
reassign_command = _command(verbs.reassign_command)
runs_command = _command(verbs.runs_command, look=True)


__all__ = [
    "Invocation",
    "archive_command",
    "assign_command",
    "assignees_command",
    "attach_command",
    "attach_rm_command",
    "attachments_command",
    "block_command",
    "boards_create_command",
    "boards_export_command",
    "boards_import_command",
    "boards_list_command",
    "boards_rename_command",
    "boards_rm_command",
    "boards_set_default_workdir_command",
    "boards_show_command",
    "boards_switch_command",
    "claim_command",
    "comment_command",
    "complete_command",
    "context_command",
    "create_command",
    "daemon_command",
    "decompose_command",
    "diagnostics_command",
    "dispatch_command",
    "edit_command",
    "gc_command",
    "heartbeat_command",
    "init_command",
    "link_command",
    "list_command",
    "log_command",
    "notify_command",
    "point_board_at",
    "promote_command",
    "reassign_command",
    "reclaim_command",
    "reopen_review_command",
    "repair_command",
    "request_changes_command",
    "request_review_command",
    "runs_command",
    "schedule_command",
    "set_model_command",
    "show_command",
    "specify_command",
    "stats_command",
    "swarm_command",
    "tail_command",
    "unblock_command",
    "unlink_command",
    "watch_command",
]
