"""`hermes kanban boards create|rm`: a board comes into being with its `board.json` and its database, and goes
either to `kanban/boards/_archived/<slug>-<time>/` (recoverable) or away. `main`'s screens and exit codes.

An archived board leaves a tombstone `board.json` (`"archived": true`, its display fields kept) at its slug, so
a stale reader cannot bring an empty board back under that name (`main` #43243); `boards create` of the same
slug clears the tombstone and starts a new board.
"""

import json
import shutil
import sys
import time
from pathlib import Path

from hermes.core.units import EpochSeconds, epoch_seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban._boards import DEFAULT, BoardError, Boards, slug_of
from hermes.services.kanban.verbs import Flags
from hermes.store.kanban import open_board


def _err(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


def set_archived(boards: Boards, slug: str, archived: bool) -> None:
    """Flip `archived` in the board's `board.json` (written by `Boards.write_meta` first), keeping its layout."""
    path = boards.directory(slug) / "board.json"
    meta = json.loads(path.read_text(encoding="utf-8-sig"))
    if meta.get("archived") is archived:
        return
    meta["archived"] = archived
    path.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def create_board(boards: Boards, slug: str, fields: dict[str, str | None]) -> Path:
    """`board.json` (the given display fields; a tombstone at the slug cleared), then the database file.
    Creating a board that exists is not an error: its fields are updated. Returns the database path."""
    boards.write_meta(slug, {key: value for key, value in fields.items() if value is not None})
    set_archived(boards, slug, False)
    database = boards.database(slug, explicit=True)
    open_board(database).close()
    return database


def create_command(ctx: Invocation) -> int:
    """`hermes kanban boards create`."""
    request = _request(ctx)
    boards, flags = request.boards, Flags(request.args)
    try:
        slug = slug_of(flags.text("slug"))
    except BoardError as error:
        return _err(f"kanban boards create: {error}", 2)
    if not slug:
        return _err("kanban boards create: slug is required", 2)
    already = slug != DEFAULT and boards.exists(slug)
    fields = {name: flags.text(name) for name in ("name", "description", "icon", "color", "default_workdir")}
    database = create_board(boards, slug, fields)
    print(
        f"Board {slug!r} {'already exists' if already else 'created'}.\n"
        f"  Display name: {boards.board(slug).name}\n"
        f"  DB path:      {database}"
    )
    if flags.flag("switch"):
        boards.switch(slug)
        print(f"  Switched to {slug!r}.")
    else:
        print(f"  Use `hermes kanban boards switch {slug}` to make it current.")
    return 0


class Refused(ValueError):
    """A board that cannot be removed; the message is `main`'s."""


def remove_board(boards: Boards, raw: str | None, *, archive: bool, now: EpochSeconds) -> Path | None:
    """Archive (the new place is returned) or delete the board `raw` names. The current-board pointer falls
    back to `default` when it named this board."""
    try:
        slug = slug_of(raw)
    except BoardError as error:
        raise Refused(str(error)) from error
    if not slug:
        raise Refused("board slug is required")
    if slug == DEFAULT:
        raise Refused("the 'default' board cannot be removed")
    directory = boards.directory(slug)
    if not directory.exists():
        raise Refused(f"board {slug!r} does not exist")
    if boards.current() == slug:
        (boards.root / "kanban" / "current").unlink(missing_ok=True)
    if not archive:
        shutil.rmtree(directory)
        return None
    prior = boards.board(slug).meta
    shelf = boards.root / "kanban" / "boards" / "_archived"
    shelf.mkdir(parents=True, exist_ok=True)
    stamp = int(now)
    target, suffix = shelf / f"{slug}-{stamp}", 1
    while target.exists():  # archived twice within a second
        target, suffix = shelf / f"{slug}-{stamp}-{suffix}", suffix + 1
    directory.rename(target)
    kept = ("name", "description", "icon", "color", "default_workdir", "project_id")
    boards.write_meta(slug, {key: _text(prior.get(key)) for key in kept if prior.get(key) is not None})
    set_archived(boards, slug, True)
    return target


def _text(value: object) -> str:
    return value if isinstance(value, str) else str(value)


def rm_command(ctx: Invocation) -> int:
    """`hermes kanban boards rm` (`delete`, the alias, deletes rather than archives)."""
    request = _request(ctx)
    flags = Flags(request.args)
    delete = flags.flag("delete") or flags.text("boards_action") == "delete"
    try:
        target = remove_board(request.boards, flags.text("slug"), archive=not delete, now=epoch_seconds(time.time()))
    except Refused as error:
        return _err(f"kanban boards rm: {error}")
    slug = slug_of(flags.text("slug"))
    if target is None:
        print(f"Board {slug!r} deleted.")
    else:
        print(
            f"Board {slug!r} archived → {target}\nRecover by moving the directory back to <root>/kanban/boards/<slug>/"
            " and deleting the archived tombstone board.json left in its place."
        )
    return 0


__all__ = ["Refused", "create_board", "create_command", "remove_board", "rm_command", "set_archived"]
