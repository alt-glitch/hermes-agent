"""`hermes logs [NAME|list]`: the tail of one Hermes log file, filtered, optionally followed.

A record is a stamped line plus the unstamped lines under it (a traceback, a long message), so a
filter decides on the stamped line and its continuation lines go with it.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterator
    from types import SimpleNamespace

    from hermes.cli.context import Context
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
_SMALL = 1024 * 1024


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


class _Records:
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


def shown_home(ctx: Context) -> str:
    from hermes.cli.entry import placeholders

    return placeholders(ctx.home, ctx.environ)["home"]


def main(ctx: Context) -> int:
    args = ctx.args
    name = args.log_name or "agent"
    if name == "list":
        return list_logs(ctx)
    if name not in FILES:
        print(f"Unknown log: {name!r}. Available: {', '.join(sorted(FILES))}")
        return 1
    path = path_of(name, ctx.home)
    if not path.exists():
        print(f"Log file not found: {path}\n(Logs are created when Hermes runs — try 'hermes chat' first)")
        return 1
    filters, problem = _filters(args)
    if problem:
        print(problem)
        return 1
    try:
        lines = _tail(path, args.lines, filters)
    except PermissionError:
        print(f"Permission denied: {path}")
        return 1
    described = [
        f"{label}={value}"
        for label, value in (
            ("level>", filters.level),
            ("session", args.session),
            ("component", args.component),
            ("since", args.since),
        )
        if value
    ]
    suffix = f" [{', '.join(described)}]" if described else ""
    mode = "Ctrl+C to stop" if args.follow else f"last {args.lines}"
    sys.stdout.write(f"--- {shown_home(ctx)}/logs/{FILES[name]}{suffix} ({mode}) ---\n" + "".join(lines))
    if args.follow:
        try:
            _follow(path, _Records(filters))
        except KeyboardInterrupt:
            print("\n--- stopped ---")
    return 0


def _filters(args: argparse.Namespace | SimpleNamespace) -> tuple[Filters, str | None]:
    since = None
    if getattr(args, "since", None):
        match = re.match(r"^(\d+)\s*([smhd])$", args.since.strip().lower())
        if match is None:
            return Filters(), f"Invalid --since value: {args.since!r}. Use format like '1h', '30m', '2d'."
        unit = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[match.group(2)]
        since = datetime.now() - timedelta(**{unit: int(match.group(1))})
    level = args.level.upper() if getattr(args, "level", None) else None
    if level is not None and level not in LEVELS:
        return Filters(), f"Invalid --level: {args.level!r}. Use DEBUG, INFO, WARNING, ERROR, or CRITICAL."
    components = None
    if getattr(args, "component", None):
        from hermes.core.log import COMPONENT_PREFIXES

        wanted = args.component.lower()
        if wanted not in COMPONENT_PREFIXES:
            return Filters(), (
                f"Unknown component: {args.component!r}. Available: {', '.join(sorted(COMPONENT_PREFIXES))}"
            )
        components = tuple(COMPONENT_PREFIXES[wanted])
    return Filters(level, getattr(args, "session", None), since, components), None


def _tail(path: Path, count: int, filters: Filters) -> list[str]:
    if not filters.active:
        return _last_lines(path, count)
    keep = _Records(filters)
    return [line for line in _last_lines(path, max(count * 20, 2000)) if keep(line)][-count:]


def _last_lines(path: Path, count: int) -> list[str]:
    """The last *count* lines; a file over 1 MB is read backwards in growing chunks."""
    size = path.stat().st_size
    if size == 0:
        return []
    if size <= _SMALL:
        return _all_lines(path)[-count:]
    lines: list[bytes] = []
    with open(path, "rb") as handle:
        position, chunk = size, 8192
        while position > 0 and len(lines) <= count + 1:
            step = min(chunk, position)
            position -= step
            handle.seek(position)
            pieces = handle.read(step).split(b"\n")
            lines = [*pieces[:-1], pieces[-1] + lines[0], *lines[1:]] if lines else pieces
            chunk = min(chunk * 2, 65536)
    return [raw.decode("utf-8", errors="replace") + "\n" for raw in lines if raw.strip()][-count:]


def _all_lines(path: Path) -> list[str]:
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        return handle.readlines()


def _follow(path: Path, keep: _Records) -> None:
    with open(path, encoding="utf-8-sig", errors="replace") as handle:
        handle.seek(0, 2)
        while True:
            line = handle.readline()
            if not line:
                time.sleep(0.3)
            elif keep(line):
                sys.stdout.write(line)
                sys.stdout.flush()


def list_logs(ctx: Context) -> int:
    folder = ctx.home.path / "logs"
    shown = shown_home(ctx)
    from_root = [p for p in (path_of(n, ctx.home) for n in sorted(ROOT_LOGS)) if p.parent != folder and p.is_file()]
    if not folder.exists() and not from_root:
        print(f"No logs directory at {shown}/logs/")
        return 0
    rows = list(_rows(folder, sorted(folder.iterdir()) if folder.exists() else [], from_root))
    print(f"Log files in {shown}/logs/:\n")
    for row in rows:
        print(row)
    if not rows:
        print("  (no log files yet — run 'hermes chat' to generate logs)")
    return 0


def _rows(folder: Path, entries: list[Path], from_root: list[Path]) -> Iterator[str]:
    for entry in [*entries, *from_root]:
        if entry.is_file() and entry.suffix == ".log":
            info = entry.stat()
            label = entry.name if entry.parent == folder else f"{entry.name} (root)"
            yield f"  {label:<25} {_size(info.st_size):>8}   {_age(datetime.fromtimestamp(info.st_mtime))}"


def _size(size: int) -> str:
    if size < 1024:
        return f"{size}B"
    return f"{size / 1024:.1f}KB" if size < _SMALL else f"{size / _SMALL:.1f}MB"


def _age(mtime: datetime) -> str:
    seconds = (datetime.now() - mtime).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds / 60)}m ago"
    return f"{int(seconds / 3600)}h ago" if seconds < 86400 else mtime.strftime("%Y-%m-%d")
