"""How every `hermes sessions` verb reaches `state.db`, and the few lines they all print.

A verb that only looks opens the file read-only (`with_reader`): a profile that never chatted reports an empty
history and keeps no `state.db`. A verb that changes rows opens it for writing (`with_store`). Either way a
file that will not open is one message naming `hermes sessions repair`, and rows this build cannot read or
change faithfully yet make the verb say it is not built, before any output.
"""

import sqlite3
import sys
from collections.abc import Callable, Mapping

from hermes.cli.context import Context, NotBuilt
from hermes.store.db import Database
from hermes.store.sessions import (
    AUTOMATED_SOURCES,
    SessionFilter,
    SessionReader,
    SessionStore,
    Unsupported,
    open_state,
    open_state_reader,
)

UNREADABLE = ("Could not open your session history database. "
              "Run: hermes sessions repair to fix it (a backup is made first).")


def with_reader[T](ctx: Context[object], action: str, use: Callable[[SessionReader], T],
                   empty: str = "No sessions found.") -> T | int:
    """*use* applied to a read-only reader; the exit code when there is nothing to read (*empty* said)."""
    try:
        db: Database | None = open_state_reader(ctx.home.path)
    except sqlite3.Error as error:
        print(UNREADABLE)
        print(f"Details: {error}")
        return 1
    if db is None:
        print(empty)
        return 0
    try:
        return use(SessionReader(db))
    except Unsupported as missing:
        raise NotBuilt(f"hermes sessions {action} over {missing}") from None
    finally:
        db.close()


def with_store(ctx: Context[object], action: str, use: Callable[[SessionStore], int]) -> int:
    try:
        db = open_state(ctx.home.path)
    except sqlite3.Error as error:
        print(UNREADABLE)
        print(f"Details: {error}")
        return 1
    try:
        return use(SessionStore(db))
    except Unsupported as missing:
        raise NotBuilt(f"hermes sessions {action} of {missing}") from None
    finally:
        db.close()


def listing_scope(source: str | None, show_all: bool) -> SessionFilter:
    """What `list` and `browse` admit: people's conversations with a message; `--all` adds automated and empty
    ones, and `--source` admits its own rows of either kind (a subagent's `tool` rows still need `--all`)."""
    excluded = () if show_all else ("tool",) if source else AUTOMATED_SOURCES
    return SessionFilter(sources=(source,) if source else None, exclude_sources=excluded,
                         min_messages=0 if show_all or source else 1)


def not_found(session_id: str) -> int:
    print(f"No session '{session_id}'. Run: hermes sessions list to find the id.")
    return 1


def dim(text: str, environ: Mapping[str, str]) -> str:
    if environ.get("NO_COLOR") is not None or environ.get("TERM") == "dumb" or not sys.stdout.isatty():
        return text
    return f"\033[2m{text}\033[0m"


def confirm(prompt: str) -> int | None:
    """None to go ahead; else the exit code after saying why not. No answer at all (stdin at its
    end and not a terminal: cron, a wrapper) is not a no, and exits 1."""
    try:
        answer = input(prompt).strip().lower() in {"y", "yes"}
    except EOFError:
        print()
        if not sys.stdin.isatty():
            print("No answer on a non-interactive stdin; nothing was changed. Pass --yes to run it unattended.")
            return 1
        answer = False
    except KeyboardInterrupt:
        print("\nInterrupted; nothing was changed.")
        return 130
    if answer:
        return None
    print("Cancelled.")
    return 0


def plugin_hooks(ctx: Context[object]) -> str | None:
    """Installed plugins hear about deletes and archives (`on_session_delete`); this build has no plugin hooks
    yet, so a verb that would fire one refuses in a profile with plugins."""
    plugins = ctx.home.path / "plugins"
    return "sessions in a profile with plugins" if plugins.is_dir() and any(plugins.iterdir()) else None
