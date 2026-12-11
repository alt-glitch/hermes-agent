"""`hermes kanban attach|attachments|attach-rm`: files attached to a task, kept under the board's attachments
directory (`<root>/kanban/attachments/<task>/` for `default`, `<board>/attachments/<task>/` for others,
`HERMES_KANBAN_ATTACHMENTS_ROOT` when a dispatcher pinned it). Workers read them at those absolute paths (the
worker's briefing lists them). `main`'s screens, its 25 MB cap and its name sanitising.
"""

import json
import mimetypes
import sys
import time
from pathlib import Path
from typing import Final

from hermes.core.ids import TaskId
from hermes.core.units import byte_count, epoch_seconds
from hermes.services.kanban import Invocation, _request
from hermes.services.kanban.boards import DEFAULT, Boards, slug_of
from hermes.services.kanban.listing import Request
from hermes.services.kanban.verbs import Board, Flags, _id, _run, _scoped
from hermes.store.kanban_details import attachments
from hermes.store.kanban_transaction import KanbanRefused
from hermes.store.kanban_writes import add_attachment, remove_attachment

MAX_BYTES: Final = 25 * 1024 * 1024  # one cap for every way in (CLI, tools, desktop)
FIELDS: Final = ("id", "filename", "content_type", "size", "uploaded_by", "stored_path", "created_at")


def attachments_root(boards: Boards, board: str | None) -> Path:
    """Where a board keeps attachments (`board`: the `--board` value; it outranks a dispatcher's pin)."""
    chosen = slug_of(board)
    pinned = boards.environ.get("HERMES_KANBAN_ATTACHMENTS_ROOT", "").strip()
    if pinned and chosen is None:
        return Path(pinned).expanduser()
    slug = boards.current(chosen)
    return boards.root / "kanban" / "attachments" if slug == DEFAULT else boards.directory(slug) / "attachments"


def safe_name(raw: str) -> str:
    """A client's filename as a plain basename: no directories, control characters or leading dots (no
    dotfiles, no traversal), at most 200 characters."""
    name = (raw or "").replace("\\", "/").split("/")[-1].strip()
    name = "".join(ch for ch in name if ch.isprintable() and ch != "\x00").strip().lstrip(".").strip()
    if not name:
        raise KanbanRefused("invalid attachment filename")
    return name[:200]


def free_path(directory: Path, name: str) -> Path:
    """`foo.pdf`, else `foo (1).pdf`, `foo (2).pdf`, ...: the first that does not exist."""
    stem, dot, ext = name.partition(".")
    candidate, n = name, 1
    while (directory / candidate).exists():
        candidate, n = f"{stem} ({n}){dot}{ext}", n + 1
    return directory / candidate


def store_file(
    board: Board,
    root: Path,
    task: TaskId,
    name: str,
    data: bytes,
    *,
    content_type: str | None = None,
    uploaded_by: str | None = None,
) -> int:
    """Write the blob under the task's directory, then its row; a blob whose row is refused is removed."""
    if len(data) > MAX_BYTES:
        raise KanbanRefused(f"attachment exceeds {MAX_BYTES // (1024 * 1024)} MB limit")
    directory = root / task
    directory.mkdir(parents=True, exist_ok=True)
    path = free_path(directory, safe_name(name))
    path.write_bytes(data)
    try:
        return add_attachment(
            board.store.db,
            task,
            epoch_seconds(time.time()),
            name=path.name,
            blob=path.resolve(),
            length=byte_count(len(data)),
            content_type=content_type,
            uploaded_by=uploaded_by,
        )
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _attach(board: Board, flags: Flags, request: Request) -> int:
    raw = flags.text("task_id") or ""
    _scoped(raw)
    source = Path(flags.text("path") or "").expanduser()
    if not source.is_file():
        print(f"kanban: no such file: {source}", file=sys.stderr)
        return 1
    data = source.read_bytes()
    name = flags.text("name") or source.name
    content_type = flags.text("content_type") or mimetypes.guess_type(name)[0]
    root = attachments_root(request.boards, request.board)
    ident = store_file(
        board,
        root,
        _id(raw),
        name,
        data,
        content_type=content_type,
        uploaded_by=flags.text("author") or request.profile,
    )
    print(f"Attached {name} to {raw} (attachment {ident}, {len(data)} bytes)")
    return 0


def attach_command(ctx: Invocation) -> int:
    """`hermes kanban attach`."""
    request = _request(ctx)
    return _run(request, lambda board, flags: _attach(board, flags, request))


def _list(board: Board, flags: Flags) -> int:
    raw = flags.text("task_id") or ""
    task = _id(raw)
    if board.store.task(task) is None:
        print(f"no such task: {raw}", file=sys.stderr)
        return 1
    found = attachments(board.store, task)
    if flags.flag("json"):
        print(json.dumps([{f: getattr(a, f) for f in FIELDS} for a in found], indent=2, ensure_ascii=True))
        return 0
    if not found:
        print(f"No attachments on {raw}")
        return 0
    print(f"Attachments on {raw}:")
    for item in found:
        by = item.uploaded_by or "-"
        print(f"  [{item.id}] {item.filename}  ({item.size} bytes, {item.content_type or '-'}, by {by})")
        print(f"        {item.stored_path}")
    return 0


def attachments_command(ctx: Invocation) -> int:
    """`hermes kanban attachments`."""
    return _run(_request(ctx), _list)


def _remove(board: Board, flags: Flags) -> int:
    ident = flags.number("attachment_id") or 0
    removed = remove_attachment(board.store.db, ident, epoch_seconds(time.time()))
    if removed is None:
        print(f"no such attachment: {ident}", file=sys.stderr)
        return 1
    if not removed.shared:
        blob = Path(removed.attachment.stored_path)
        try:
            if blob.is_file():
                blob.unlink()
        except OSError:
            pass  # the row is gone, which is what the user asked; a stuck blob is only disk space
    print(f"Deleted attachment {ident} ({removed.attachment.filename}) from {removed.attachment.task_id}")
    return 0


def attach_rm_command(ctx: Invocation) -> int:
    """`hermes kanban attach-rm`."""
    return _run(_request(ctx), _remove)


__all__ = [
    "MAX_BYTES",
    "attach_command",
    "attach_rm_command",
    "attachments_command",
    "attachments_root",
    "free_path",
    "safe_name",
    "store_file",
]
