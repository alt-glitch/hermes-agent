"""`hermes kanban boards switch|show|rename|set-default-workdir`: the current-board pointer and `board.json`,
with `main`'s screens and exit codes. Filesystem only, so they work before any board file exists, and
they ignore `--board` (they name their board themselves).
"""

from __future__ import annotations

import sys

from hermes.services.kanban._boards import BoardError, Boards, slug_of
from hermes.services.kanban._read import Request
from hermes.services.kanban.verbs import Flags


def _err(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


def _slug(boards: Boards, raw: str | None, verb: str, *, must_exist: bool) -> str | int:
    """The board a `boards` verb names, or the exit code after `main`'s message."""
    try:
        slug = slug_of(raw)
    except BoardError as error:
        return _err(f"kanban boards {verb}: {error}", 2)
    if must_exist:
        if not slug or not boards.exists(slug):
            return _err(f"kanban boards {verb}: board {raw!r} does not exist")
    elif not slug:
        return _err(f"kanban boards {verb}: slug is required", 2)
    return slug


def _counts(boards: Boards, slug: str) -> dict[str, int]:
    from hermes.services.kanban._read import _counts as counts

    return counts(boards, slug)


def switch_command(request: Request) -> int:
    """`hermes kanban boards switch`."""
    boards = request.boards
    slug = _slug(boards, Flags(request.args).text("slug"), "switch", must_exist=False)
    if isinstance(slug, int):
        return slug
    if not boards.exists(slug):
        return _err(
            f"kanban boards switch: board {slug!r} does not exist. Create it with `hermes kanban boards create {slug}`."
        )
    if boards.board(slug).archived:
        return _err(f"kanban boards switch: board {slug!r} is archived.")
    boards.switch(slug)
    print(f"Active board is now {slug!r}.")
    return 0


def show_command(request: Request) -> int:
    """`hermes kanban boards show`."""
    boards = request.boards
    current = boards.current()
    board = boards.board(current)
    counts = _counts(boards, current)
    print(f"Current board: {current}\n  Display name: {board.name}")
    description = board.meta.get("description")
    if description:
        print(f"  Description:  {description}")
    shown = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    print(
        f"  DB path:      {boards.database(current, explicit=True)}\n"
        f"  Tasks:        {sum(counts.values())} total" + (f" ({shown})" if counts else "")
    )
    return 0


def rename_command(request: Request) -> int:
    """`hermes kanban boards rename`."""
    flags = Flags(request.args)
    slug = _slug(request.boards, flags.text("slug"), "rename", must_exist=True)
    if isinstance(slug, int):
        return slug
    meta = request.boards.write_meta(slug, {"name": flags.text("name")})
    print(f"Board {slug!r} renamed to {meta['name']!r}.")
    return 0


def set_default_workdir_command(request: Request) -> int:
    """`hermes kanban boards set-default-workdir`."""
    flags = Flags(request.args)
    slug = _slug(request.boards, flags.text("slug"), "set-default-workdir", must_exist=True)
    if isinstance(slug, int):
        return slug
    workdir = request.boards.write_meta(slug, {"default_workdir": flags.text("path")}).get("default_workdir")
    if workdir:
        print(f"Board {slug!r} default workdir set to {workdir!r}.")
    else:
        print(f"Board {slug!r} default workdir cleared.")
    return 0


__all__ = ["rename_command", "set_default_workdir_command", "show_command", "switch_command"]
