"""`hermes logs [NAME|list]`: the tail of one Hermes log file, filtered, optionally followed.

A record is a stamped line plus the unstamped lines under it (a traceback, a long message), so a
filter decides on the stamped line and its continuation lines go with it.
"""

import errno
import io
import os
import re
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator
    from typing import BinaryIO

from hermes.core.home import Home

FILES = {
    "agent": "agent.log",
    "errors": "errors.log",
    "gateway": "gateway.log",
    "gui": "gui.log",
    "desktop": "desktop.log",
    "update": "update.log",
    "handoff": "desktop-update-handoff.log",
    "mcp": "mcp-stderr.log",
}
# `hermes update` changes the install every profile shares, so its logs are the root home's.
ROOT_LOGS = frozenset({"update", "handoff"})
LEVELS = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}
_STAMP = re.compile(r"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2})")
_LEVEL = re.compile(r"\s(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s")
_LOGGER = re.compile(r"\s(?:DEBUG|INFO|WARNING|ERROR|CRITICAL)(?:\s+\[.*?\])?\s+(\S+):")
SMALL = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Filters:
    level: str | None = None
    session: str | None = None
    since: datetime | None = None
    components: tuple[str, ...] | None = None

    @property
    def active(self) -> bool:
        return any(v is not None for v in (self.level, self.session, self.since, self.components))

    def passes(self, line: str) -> bool:
        stamp = _stamp(line)
        if self.since is not None and stamp is not None and stamp < self.since:
            return False
        level = _LEVEL.search(line)
        if self.level is not None and level is not None and LEVELS[level.group(1)] < LEVELS[self.level]:
            return False
        if self.session is not None and self.session not in line:
            return False
        if self.components is None:
            return True
        logger = _LOGGER.search(line)
        return logger is not None and logger.group(1).removeprefix("hermes_agent.").startswith(self.components)


def _stamp(line: str) -> datetime | None:
    found = _STAMP.search(line)
    if found is None:
        return None
    try:
        return datetime.strptime(found.group(1).replace("T", " "), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


class Records:
    """A filter over consecutive lines of one file: an unstamped line takes the verdict of the record
    above it; before any record, it passes only filters that need no stamp or level."""

    def __init__(self, filters: Filters) -> None:
        self.filters, self.carry = filters, None

    def __call__(self, line: str) -> bool:
        if _stamp(line) is not None:
            self.carry = self.filters.passes(line)
        elif self.carry is None:
            return self.filters.since is None and self.filters.level is None and self.filters.passes(line)
        return bool(self.carry)


def path_of(name: str, home: Home) -> Path:
    return (home.root if name in ROOT_LOGS else home.path) / "logs" / FILES[name]


@contextmanager
def open_log(path: Path) -> Generator[BinaryIO]:
    """Bind the selected log and its directory before touching any log bytes.

    Pin the folder where dir_fd is available. Also check both identities on
    open for platforms without descriptor-relative or no-follow support.
    """
    folder = path.parent.lstat()
    if not stat.S_ISDIR(folder.st_mode):
        raise OSError(errno.ENOTDIR, "Expected a logs directory")
    selected = path.lstat()
    if not stat.S_ISREG(selected.st_mode):
        raise OSError(errno.EINVAL, "Expected a regular log")

    def acquire(name: str, flags: int) -> int:
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        flags |= nofollow | getattr(os, "O_NONBLOCK", 0)
        if os.open not in os.supports_dir_fd:
            return os.open(name, flags)
        directory = os.open(path.parent, getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | nofollow)
        try:
            if not os.path.samestat(folder, os.fstat(directory)):
                raise OSError(errno.EINVAL, "Logs directory changed during read")
            return os.open(path.name, flags, dir_fd=directory)
        finally:
            os.close(directory)

    with open(path, "rb", opener=acquire) as handle:
        if not os.path.samestat(selected, os.fstat(handle.fileno())) or not os.path.samestat(
                folder, path.parent.lstat()):
            raise OSError(errno.EINVAL, "Log changed during read")
        yield handle


def tail(path: Path, count: int, filters: Filters) -> list[str]:
    with open_log(path) as handle:
        return read_tail(handle, count, filters)


def read_tail(handle: BinaryIO, count: int, filters: Filters) -> list[str]:
    """Read a single snapshot, leaving the stream at its end for --follow."""
    size = os.fstat(handle.fileno()).st_size
    if not size:
        return []
    limit = max(count * 20, 2000) if filters.active else count
    lines = _last_lines(handle, size, limit)
    handle.seek(size)
    if not filters.active:
        return lines
    keep = Records(filters)
    return [line for line in lines if keep(line)][-count:]


def _last_lines(handle: BinaryIO, size: int, count: int) -> list[str]:
    """The last *count* lines. Read a file over 1 MB backwards in growing chunks."""
    if size <= SMALL:
        text = handle.read(size).decode("utf-8-sig", errors="replace")
        return io.StringIO(text, newline=None).readlines()[-count:]
    lines: list[bytes] = []
    position, chunk = size, 8192
    while position > 0 and len(lines) <= count + 1:
        step = min(chunk, position)
        position -= step
        handle.seek(position)
        pieces = handle.read(step).split(b"\n")
        lines = [*pieces[:-1], pieces[-1] + lines[0], *lines[1:]] if lines else pieces
        chunk = min(chunk * 2, 65536)
    return [raw.decode("utf-8", errors="replace") + "\n" for raw in lines if raw.strip()][-count:]
