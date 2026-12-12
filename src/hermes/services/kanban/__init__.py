"""`hermes kanban` and `hermes project`: boards shared by every profile, read and changed through
`hermes.store.kanban` and `hermes.store.projects` (the stores lead's), never a second store.

Board identity, moves and worker identity live in `hermes.kanban`.

- ``listing``: `kanban list`, `kanban stats`, `kanban boards list`, as `main` prints them.
- ``verbs``: the verbs that change a board (`create`, `comment`, `assign`, `link`, `unlink`, `archive`,
  `unblock`, `complete`, `block`, `reclaim`, `reassign`), `main`'s screens and exit codes.
- ``board_verbs``: `kanban boards create|rm|switch|show|rename|set-default-workdir`.
- ``dispatcher``: one dispatcher tick (renew, sweep, promote, claim, spawn) with processes passed in.
"""

import sqlite3
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from hermes.kanban.boards import BoardError, Boards
from hermes.services.kanban import board_verbs, verbs
from hermes.services.kanban.listing import Request, list_boards, list_tasks, request_of, stats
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


def _command(verb: Callable[[Request], int]) -> Callable[[Invocation], int]:
    """Resolve the board under the same lock that protects an archive or rename."""
    def command(ctx: Invocation) -> int:
        profile = ctx.environ.get("HERMES_PROFILE") or ctx.home.profile.name
        request = request_of(ctx.home.root, ctx.environ, ctx.args, profile)
        try:
            with request.boards.lock():
                return verb(request)
        except (OSError, sqlite3.Error, StoreError, BoardError) as error:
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


list_command = _command(lambda request: list_tasks(request, print))
stats_command = _command(lambda request: stats(request, print))
boards_list_command = _command(lambda request: list_boards(request, print))
boards_create_command = _command(board_verbs.create_command)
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
reassign_command = _command(verbs.reassign_command)
runs_command = _command(verbs.runs_command)


__all__ = [
    "Invocation",
    "archive_command",
    "assign_command",
    "block_command",
    "boards_create_command",
    "boards_list_command",
    "boards_rename_command",
    "boards_rm_command",
    "boards_set_default_workdir_command",
    "boards_show_command",
    "boards_switch_command",
    "comment_command",
    "complete_command",
    "create_command",
    "link_command",
    "list_command",
    "point_board_at",
    "reassign_command",
    "reclaim_command",
    "runs_command",
    "stats_command",
    "unblock_command",
    "unlink_command",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["dispatcher"]
