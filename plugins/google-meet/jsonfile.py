"""JSON files shared by the tools, the bot, the node registry and the node server (`main`'s `_jsonfile` plus the
two Hermes helpers its modules imported: `utils.atomic_json_write` and `hermes_cli.auth._file_lock`)."""

import contextlib
import json
import os
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # Windows: the plugin offers nothing there (platform check), the lock is depth-only
    fcntl = None  # type: ignore[assignment]

_say_queue_lock_holder = threading.local()


def read_json(path: Path) -> Any | None:
    """Parsed JSON from *path*, or None when missing/unreadable/malformed."""
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def atomic_json_write(path: Path, data: Any, *, mode: int | None = None) -> None:
    """*data* as indented UTF-8 JSON, written to a temporary file beside *path* and moved over it. *mode* is set
    on the temporary file before the move (0o600: never readable by others, not even for a moment); without one a
    new file gets the process umask's mode and an existing one keeps its own (`main`'s `atomic_json_write`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        try:
            mode = path.stat().st_mode & 0o7777
        except FileNotFoundError:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
    text = json.dumps(data, indent=2, ensure_ascii=False)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.stem}_", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            if hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), mode)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


@contextlib.contextmanager
def say_queue_lock(queue_path: Path) -> Iterator[None]:
    """Cross-process lock around ``say_queue.jsonl`` edits (`main`'s d5442d0a47). The bot's speaker re-reads and
    rewrites the queue to drop what it spoke; an agent-side append landing in between would be wiped by the
    rewrite. Reentrant per thread; 10 s to get it."""
    if getattr(_say_queue_lock_holder, "depth", 0) > 0:
        _say_queue_lock_holder.depth += 1
        try:
            yield
        finally:
            _say_queue_lock_holder.depth -= 1
        return
    lock_path = queue_path.with_name(queue_path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as lock_file:
        if fcntl is not None:
            deadline = time.monotonic() + 10.0
            while True:
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for say queue lock ({lock_path})") from None
                    time.sleep(0.05)
        _say_queue_lock_holder.depth = 1
        try:
            yield
        finally:
            _say_queue_lock_holder.depth = 0
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
