"""Stage the bytes first, then register them in the same transaction as the handoff."""

import mimetypes
import os
import re
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path

from hermes.core.ids import task_id
from hermes.kanban.boards import Boards
from hermes.kanban.cleanup import scratch_directory
from hermes.store.kanban import Task
from hermes.store.kanban_writes import KanbanRefused, Upload

MAX_BYTES = 25 * 1024 * 1024


def _save(folder: Path, name: str, data: bytes) -> Path:
    if len(data) > MAX_BYTES:
        raise KanbanRefused("attachment exceeds 25 MB limit")
    leaf = name.replace(chr(92), "/").rsplit("/", 1)[-1]
    leaf = "".join(char for char in leaf if char.isprintable()).strip().lstrip(".").strip()[:200]
    if not leaf or ":" in leaf:
        raise KanbanRefused("invalid attachment filename")
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink():
        raise KanbanRefused("refusing an attachment directory symlink")
    stem, dot, suffix = leaf.partition(".")
    serial = 0
    while True:
        target = folder / (f"{stem} ({serial}){dot}{suffix}" if serial else leaf)
        try:
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        except FileExistsError:
            serial += 1
            continue
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(data)
            return target.absolute()
        except BaseException:
            target.unlink(missing_ok=True)
            raise


@contextmanager
def stage(folder: Path, name: str, data: bytes, mime: str | None, author: str) -> Generator[Upload]:
    path = _save(folder, name, data)
    try:
        yield Upload(path, len(data), mime, author)
    except BaseException:
        with suppress(OSError):
            path.unlink(missing_ok=True)
        raise


@contextmanager
def preserve(folder: Path, workspace: Path | None, paths: list[str], author: str) -> Generator[list[Upload]]:
    """Only copy declared files inside managed scratch space. Other workspace paths remain references."""
    from contextlib import ExitStack

    staged: list[Upload] = []
    with ExitStack() as rollback:
        if workspace is not None:
            root = workspace.resolve()
            for index, raw in enumerate(paths):
                source = Path(raw).expanduser()
                if not source.is_absolute() or not source.resolve().is_relative_to(root):
                    continue
                if not source.is_file():
                    raise KanbanRefused(f"scratch artifact is unavailable: {raw}. Fix its path and retry the handoff.")
                with source.open("rb") as stream:
                    data = stream.read(MAX_BYTES + 1)
                mime = mimetypes.guess_file_type(source)[0]
                file = rollback.enter_context(stage(folder, source.name, data, mime, author))
                paths[index] = str(file.path)
                staged.append(file)
        yield staged


@contextmanager
def handoff(
    boards: Boards, slug: str, task: Task, *, explicit: bool, metadata: dict[str, object] | None,
    summary: str | None, result: str | None = None, review: bool = False,
) -> Generator[tuple[dict[str, object] | None, list[Upload]]]:
    """Promote scratch deliverables before the last task using the workspace can release it.

    Older workers put the absolute file path only in the result or summary. Retain those files
    as well, without treating arbitrary paths in the text as a request to upload local files.
    """
    root = boards.workspaces(slug, explicit=explicit)
    scratch = scratch_directory(root, task)
    data = dict(metadata or {})
    raw = data.get("artifacts")
    paths = [p.strip() for p in raw if isinstance(p, str) and p.strip()] if isinstance(raw, list) else []
    if scratch is not None:
        text = "\n".join(part for part in (summary, result) if part)
        for match in re.finditer(re.escape(str(scratch)) + r"""[/\\][^\s`"'<>]+""", text):
            candidate = Path(match.group().rstrip(".,;:!?)]}"))
            if candidate.resolve().is_relative_to(scratch.resolve()) and candidate.is_file():
                paths.append(str(candidate))
    paths = list(dict.fromkeys(paths))
    if paths:
        data["artifacts"] = paths
    author = "kanban_request_review" if review else "kanban_complete"
    folder = boards.attachments(slug, explicit=explicit) / task_id(task.id)
    with preserve(folder, scratch, paths, author) as uploads:
        yield data or None, uploads
