"""One execution's cancellation marker shared by the tool, Desktop and scheduler."""

import contextlib
import os
import stat
import tempfile
from pathlib import Path
from typing import Protocol

DEFAULT_REASON = "cancelled on request (hermes cron cancel)"


class Attempt(Protocol):
    @property
    def id(self) -> str: ...


def marker(cron_dir: Path, attempt: Attempt) -> Path:
    """Requests name an execution, never a job. A newer run must not inherit a Stop."""
    execution_id = attempt.id
    if not execution_id or any(sep in execution_id for sep in "/\\") or execution_id in (".", ".."):
        raise ValueError(f"Not a usable execution id: {execution_id!r}")
    return cron_dir / "cancels" / f"{execution_id}.cancel"


def request_cancel(cron_dir: Path, attempt: Attempt, reason: str | None) -> None:
    """Idempotent: the first request's reason stays."""
    path = marker(cron_dir, attempt)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = (reason or DEFAULT_REASON).strip().encode("utf-8")
    # Publish the whole reason at once. An exclusive create is still possible
    # on filesystems without links, where racing readers may see a blank file.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as temp:
        temp.write(body)
        temp.close()
        try:
            os.link(temp.name, path)
        except FileExistsError:
            return
        except OSError:
            with contextlib.suppress(FileExistsError):
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as handle:
                    handle.write(body)


def reason(cron_dir: Path, attempt: Attempt) -> str | None:
    """Even a writer interrupted after creating the file has requested cancellation."""
    path = marker(cron_dir, attempt)
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as handle:
            return handle.read(4096).decode("utf-8", errors="replace").strip() or DEFAULT_REASON
    except OSError:
        return None


def clear(cron_dir: Path, attempt: Attempt) -> None:
    with contextlib.suppress(OSError):
        marker(cron_dir, attempt).unlink(missing_ok=True)
