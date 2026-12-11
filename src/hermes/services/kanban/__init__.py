"""`hermes kanban` and `hermes project`: boards shared by every profile, read and changed through
`hermes.store.kanban` and `hermes.store.projects` (the stores lead's), never a second store.

- ``boards``: which board a command means (`--board`, `HERMES_KANBAN_BOARD`, `kanban/current`,
  `HERMES_KANBAN_DB`), board metadata (`board.json`), the board list.
- ``listing``: `kanban list`, `kanban stats`, `kanban boards list`, as `main` prints them.
- ``verbs``: the verbs that change a board (`create`, `comment`, `assign`, `link`, `unlink`, `archive`,
  `unblock`, `complete`, `block`, `reclaim`, `reassign`), `main`'s screens and exit codes.
- ``show``: `kanban show` and `kanban diagnostics`; ``diagnostics``: the distress rules both print;
  ``settings``: the `kanban` section of `config.yaml`, parsed once; ``reads``: `stats`, `assignees`, `log`.
- ``board_verbs``: `kanban boards switch|show|rename|set-default-workdir`.
- ``moves``: `move_task`, a person's move of one card (the RPC's `kanban.move`).
- ``dispatch_commands``: `kanban dispatch` and `kanban daemon`; ``host``: the dispatcher as a process
  (`serve`, one pass over the boards); ``spawn``: a worker's assignment and environment; ``worker``: the
  claim holder that runs the assignee's agent (`python -m hermes.services.kanban.worker`).
- ``task_changes``: `init`, `claim`, `heartbeat`, `set-model`, `edit`, `promote`.
- ``workers``: is a worker process still ours, and stop it (fingerprint-checked signals).
- ``dispatcher``: one dispatcher tick (renew, sweep, promote, claim, spawn) with processes passed in.
"""

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from hermes.core.home import Home


class Invocation(Protocol):
    @property
    def home(self) -> Home: ...

    @property
    def environ(self) -> Mapping[str, str]: ...

    @property
    def args(self) -> Any: ...


def _request(ctx: Invocation) -> Any:
    from hermes.services.kanban.listing import request_of

    profile = ctx.environ.get("HERMES_PROFILE") or ctx.home.profile.name
    return request_of(ctx.home.root, ctx.environ, ctx.args, profile, ctx.home.path)


def list_command(ctx: Invocation) -> int:
    """`hermes kanban list`."""
    from hermes.services.kanban.listing import list_tasks

    return list_tasks(_request(ctx), print)


def stats_command(ctx: Invocation) -> int:
    """`hermes kanban stats`."""
    from hermes.services.kanban.listing import stats

    return stats(_request(ctx), print)


def boards_list_command(ctx: Invocation) -> int:
    """`hermes kanban boards list`."""
    from hermes.services.kanban.listing import list_boards

    return list_boards(_request(ctx), print)


def point_board_at(data_root: Path, environ: Mapping[str, str], board: str, workdir: str) -> bool:
    """`hermes project bind-board`: the bound board's `default_workdir` becomes the project's primary
    folder when the board exists (best effort, as `main`: False when nothing was written)."""
    from hermes.services.kanban.boards import DEFAULT, BoardError, Boards, slug_of

    boards = Boards.at(data_root, environ)
    try:
        slug = slug_of(board)
    except BoardError:
        return False
    if not slug or not (slug == DEFAULT or boards.exists(slug)):
        return False
    try:
        boards.write_meta(slug, {"default_workdir": workdir})
    except OSError:
        return False
    return True


def _board_verb(name: str):
    def command(ctx: Invocation) -> int:
        from hermes.services.kanban import board_verbs

        return int(getattr(board_verbs, f"{name}_command")(_request(ctx)))

    command.__name__ = f"boards_{name}_command"
    command.__doc__ = f"`hermes kanban boards {name.replace('_', '-')}`."
    return command


boards_switch_command = _board_verb("switch")
boards_show_command = _board_verb("show")
boards_rename_command = _board_verb("rename")
boards_set_default_workdir_command = _board_verb("set_default_workdir")


def _verb(name: str):
    def command(ctx: Invocation) -> int:
        from hermes.services.kanban import verbs

        handler = getattr(verbs, f"{name}_command")
        return int(handler(_request(ctx)))

    command.__name__ = f"{name}_command"
    command.__doc__ = f"`hermes kanban {name}`."
    return command


def create_command(ctx: Invocation) -> int:
    """`hermes kanban create`."""
    from hermes.services.kanban.verbs import create_command as create

    return create(_request(ctx), ctx.home.path)


def _shown(name: str):
    def command(ctx: Invocation) -> int:
        from hermes.services.kanban import show

        return int(getattr(show, f"{name}_command")(_request(ctx)))

    command.__name__ = f"{name}_command"
    command.__doc__ = f"`hermes kanban {name}`."
    return command


show_command = _shown("show")
diagnostics_command = _shown("diagnostics")


def _read_verb(name: str):
    def command(ctx: Invocation) -> int:
        from hermes.services.kanban import reads

        return int(getattr(reads, f"{name}_command")(_request(ctx)))

    command.__name__ = f"{name}_command"
    command.__doc__ = f"`hermes kanban {name}`."
    return command


def _dispatching(name: str):
    def command(ctx: Invocation) -> int:
        from hermes.services.kanban import dispatch_commands

        return int(getattr(dispatch_commands, f"{name}_command")(_request(ctx)))

    command.__name__ = f"{name}_command"
    command.__doc__ = f"`hermes kanban {name}`."
    return command


def _change(name: str):
    def command(ctx: Invocation) -> int:
        from hermes.services.kanban import task_changes

        return int(getattr(task_changes, f"{name}_command")(_request(ctx)))

    command.__name__ = f"{name}_command"
    command.__doc__ = f"`hermes kanban {name.replace('_', '-')}`."
    return command


init_command = _change("init")
claim_command = _change("claim")
heartbeat_command = _change("heartbeat")
set_model_command = _change("set_model")
edit_command = _change("edit")
promote_command = _change("promote")
schedule_command = _change("schedule")
dispatch_command = _dispatching("dispatch")
daemon_command = _dispatching("daemon")
stats_command = _read_verb("stats")
assignees_command = _read_verb("assignees")
log_command = _read_verb("log")
comment_command = _verb("comment")
assign_command = _verb("assign")
link_command = _verb("link")
unlink_command = _verb("unlink")
archive_command = _verb("archive")
unblock_command = _verb("unblock")
complete_command = _verb("complete")
block_command = _verb("block")
reclaim_command = _verb("reclaim")
reassign_command = _verb("reassign")
runs_command = _verb("runs")


__all__ = [
    "Invocation",
    "archive_command",
    "assign_command",
    "assignees_command",
    "block_command",
    "boards_list_command",
    "boards_rename_command",
    "boards_set_default_workdir_command",
    "boards_show_command",
    "boards_switch_command",
    "claim_command",
    "comment_command",
    "complete_command",
    "create_command",
    "daemon_command",
    "diagnostics_command",
    "dispatch_command",
    "edit_command",
    "heartbeat_command",
    "init_command",
    "link_command",
    "list_command",
    "log_command",
    "point_board_at",
    "promote_command",
    "reassign_command",
    "reclaim_command",
    "runs_command",
    "schedule_command",
    "set_model_command",
    "show_command",
    "stats_command",
    "unblock_command",
    "unlink_command",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["dispatcher"]
