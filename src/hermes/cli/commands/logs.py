"""`hermes logs [NAME|list]`: the tail of one Hermes log file, filtered, optionally followed.

A record is a stamped line plus the unstamped lines under it (a traceback, a long message), so a
filter decides on the stamped line and its continuation lines go with it.
"""

import io
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.log_tail import (
    FILES,
    LEVELS,
    ROOT_LOGS,
    SMALL,
    Clause,
    Components,
    Filters,
    Mentions,
    MinLevel,
    Records,
    Since,
    open_log,
    path_of,
    read_tail,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import BinaryIO

    from hermes.cli.context import Context
    from hermes.cli.table.logs import Logs

def shown_home(ctx: Context[object]) -> str:
    from hermes.cli.entry import placeholders

    return placeholders(ctx.home, ctx.environ)["home"]


def main(ctx: Context[Logs]) -> int:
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
    described = [
        f"{label}={value}"
        for label, value in (
            ("level>", args.level and args.level.upper()),
            ("session", args.session),
            ("component", args.component),
            ("since", args.since),
        )
        if value
    ]
    suffix = f" [{', '.join(described)}]" if described else ""
    mode = "Ctrl+C to stop" if args.follow else f"last {args.lines}"
    try:
        # The local command, unlike remote log reads, also accepts a user's
        # linked log. Resolve it once, then follow only that regular file.
        with open_log(path.resolve(strict=True)) as handle:
            lines = read_tail(handle, args.lines, filters)
            sys.stdout.write(f"--- {shown_home(ctx)}/logs/{FILES[name]}{suffix} ({mode}) ---\n" + "".join(lines))
            if args.follow:
                try:
                    _follow(handle, Records(filters))
                except KeyboardInterrupt:
                    print("\n--- stopped ---")
    except PermissionError:
        print(f"Permission denied: {path}")
        return 1
    except OSError:
        print(f"Cannot read log: {path}")
        return 1
    return 0


def _filters(args: Logs) -> tuple[Filters, str | None]:
    clauses: list[Clause] = []
    if args.since:
        match = re.match(r"^(\d+)\s*([smhd])$", args.since.strip().lower())
        if match is None:
            return Filters(), f"Invalid --since value: {args.since!r}. Use format like '1h', '30m', '2d'."
        unit = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[match.group(2)]
        clauses.append(Since(datetime.now() - timedelta(**{unit: int(match.group(1))})))
    level = args.level.upper() if args.level else None
    if level is not None and level not in LEVELS:
        return Filters(), f"Invalid --level: {args.level!r}. Use DEBUG, INFO, WARNING, ERROR, or CRITICAL."
    if level is not None:
        clauses.append(MinLevel(level))
    if args.session is not None:
        clauses.append(Mentions(args.session))
    if args.component:
        from hermes.core.log import COMPONENT_PREFIXES

        wanted = args.component.lower()
        if wanted not in COMPONENT_PREFIXES:
            return Filters(), (
                f"Unknown component: {args.component!r}. Available: {', '.join(sorted(COMPONENT_PREFIXES))}"
            )
        clauses.append(Components(tuple(COMPONENT_PREFIXES[wanted])))
    return Filters(tuple(clauses)), None


def _follow(stream: BinaryIO, keep: Records) -> None:
    with io.TextIOWrapper(stream, encoding="utf-8-sig", errors="replace") as handle:
        while True:
            line = handle.readline()
            if not line:
                time.sleep(0.3)
            elif keep(line):
                sys.stdout.write(line)
                sys.stdout.flush()


def list_logs(ctx: Context[object]) -> int:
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
    return f"{size / 1024:.1f}KB" if size < SMALL else f"{size / SMALL:.1f}MB"


def _age(mtime: datetime) -> str:
    seconds = (datetime.now() - mtime).total_seconds()
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds / 60)}m ago"
    return f"{int(seconds / 3600)}h ago" if seconds < 86400 else mtime.strftime("%Y-%m-%d")
