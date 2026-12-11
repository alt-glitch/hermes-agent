"""`hermes sessions`: the session history in this profile's `state.db`.

Commands that only look (`list`, `stats`) open the file read-only: a profile that never chatted
reports an empty history and keeps no `state.db`.
"""

from __future__ import annotations

import contextlib
import os
import sys
import time
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from hermes.cli.context import Context
    from hermes.store.db import Database
    from hermes.store.sessions import ListedSession, SessionReader, SessionStore


def main(ctx: Context) -> int:
    """Bare `hermes sessions`: the picker on a terminal, else the list."""
    if sys.stdin.isatty() and sys.stdout.isatty():
        raise NotBuilt("hermes sessions (the interactive picker)")
    return list_sessions(ctx)


def list_sessions(ctx: Context) -> int:
    from hermes.store.sessions import AUTOMATED_SOURCES, SessionFilter

    args = ctx.args
    source, show_all = getattr(args, "source", None), bool(getattr(args, "all", False))
    limit = int(getattr(args, "limit", 20))
    excluded = () if show_all else ("tool",) if source else AUTOMATED_SOURCES
    admit = SessionFilter(sources=(source,) if source else None, exclude_sources=excluded,
                          min_messages=0 if show_all or source else 1)
    probe = limit + 1 if limit > 0 else limit  # one row past the cap says whether the list was cut
    found = _with_reader(ctx, "list", lambda reader: reader.list_conversations(admit, probe))
    if isinstance(found, int):
        return found
    truncated = 0 < limit < len(found)
    rows = found[:limit] if truncated else found
    needle = (getattr(args, "workspace", None) or "").strip()
    if needle:
        rows = [r for r in rows if _in_workspace(r, needle.lower())]
    if not rows:
        print("No sessions found.")
        return 0
    for line in render_list(rows, bool(needle), time.time()):
        print(line)
    if truncated:
        print(_dim(f"  … more not shown (use --limit {limit * 2} to see more)", ctx.environ))
    return 0


def stats(ctx: Context) -> int:
    from hermes.store.sessions import SessionFilter

    def report(reader: SessionReader) -> list[str]:
        lines = [f"Total sessions: {reader.count(SessionFilter(listable_only=False))}",
                 f"Total messages: {reader.message_total()}"]
        for source in ("cli", "telegram", "discord", "whatsapp", "slack"):
            count = reader.count(SessionFilter(sources=(source,), listable_only=False))
            if count > 0:
                lines.append(f"  {source}: {count} sessions")
        path = reader.db.path
        if path.exists():
            lines.append(f"Database size: {path.stat().st_size / (1024 * 1024):.1f} MB")
        return lines

    found = _with_reader(ctx, "stats", report, "Total sessions: 0\nTotal messages: 0")
    if isinstance(found, int):
        return found
    print("\n".join(found))
    return 0


def export(ctx: Context) -> int:
    """`hermes sessions export`: a JSONL backup of one session, a selection, or every session."""
    from hermes.cli.commands import _sessions_export

    _sessions_export.refuse_unbuilt(ctx.args)
    return _with_reader(ctx, "export", lambda reader: _sessions_export.run(ctx, reader))


def _with_reader[T](ctx: Context, action: str, use: Callable[[SessionReader], T], empty: str = "No sessions found.",
                    ) -> T | int:
    """*use* applied to a read-only reader; the exit code when there is nothing to read (*empty* said)."""
    import sqlite3

    from hermes.store.db import SchemaMismatch
    from hermes.store.sessions import SessionReader, Unsupported, open_state_reader

    try:
        db: Database | None = open_state_reader(ctx.home.path)
    except SchemaMismatch:
        raise NotBuilt(f"hermes sessions {action} on a state.db from another schema version") from None
    except sqlite3.Error as error:
        print("Could not open your session history database. "
              "Run: hermes sessions repair to fix it (a backup is made first).")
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


def _in_workspace(row: ListedSession, needle: str) -> bool:
    key = (row.workspace or "").lower()
    return bool(key) and (needle in key or needle == os.path.basename(key.rstrip("/\\")))


def render_list(rows: list[ListedSession], filtering: bool, now: float) -> list[str]:
    """The header, its rule and one line per row; the layout depends on which columns carry data."""
    with_workspace = filtering or any(r.workspace for r in rows)
    with_titles = any(r.title for r in rows)

    def ws(r: ListedSession) -> str:
        key = r.workspace
        return ((os.path.basename(key.rstrip("/\\")) or key) if key else "—")[:16]

    def title(r: ListedSession, n: int) -> str:
        return (r.title or "—")[:n]

    def ago(r: ListedSession) -> str:
        return relative_time(r.last_active, now)

    def src(r: ListedSession) -> str:  # "<created>→<current>" when the row moved surfaces
        return f"{r.created_source}→{r.source}" if r.created_source and r.created_source != r.source else r.source

    layouts: dict[tuple[bool, bool], tuple[str, int, Callable[[ListedSession], str]]] = {
        (True, True): (f"{'Title':<28} {'Workspace':<18} {'Last Active':<13} ID", 110,
                       lambda r: f"{title(r, 26):<28} {ws(r):<18} {ago(r):<13} {r.id}"),
        (True, False): (f"{'Preview':<38} {'Workspace':<18} {'Last Active':<13} {'Src':<16} ID", 110,
                        lambda r: f"{r.preview[:36]:<38} {ws(r):<18} {ago(r):<13} {src(r):<16} {r.id}"),
        (False, True): (f"{'Title':<32} {'Preview':<40} {'Last Active':<13} ID", 110,
                        lambda r: f"{title(r, 30):<32} {r.preview[:38]:<40} {ago(r):<13} {r.id}"),
        (False, False): (f"{'Preview':<50} {'Last Active':<13} {'Src':<16} ID", 105,
                         lambda r: f"{r.preview[:48]:<50} {ago(r):<13} {src(r):<16} {r.id}"),
    }
    header, rule, line = layouts[(with_workspace, with_titles)]
    return [header, "─" * rule, *(line(r) for r in rows)]


def relative_time(ts: float | None, now: float) -> str:
    """`just now`, `5m ago`, `3h ago`, `yesterday`, `4d ago`, else the local date; `?` when unknown."""
    import datetime
    import math

    if not ts or not isinstance(ts, (int, float)) or math.isnan(ts) or not 0.0 <= ts <= 4_200_000_000.0:
        return "?"
    delta = now - ts
    for bound, unit in ((60, None), (3600, 60), (86400, 3600)):
        if delta < bound:
            return "just now" if unit is None else f"{int(delta / unit)}{'m' if unit == 60 else 'h'} ago"
    if delta < 172800:
        return "yesterday"
    if delta < 604800:
        return f"{int(delta / 86400)}d ago"
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _dim(text: str, environ: Mapping[str, str]) -> str:
    if environ.get("NO_COLOR") is not None or environ.get("TERM") == "dumb" or not sys.stdout.isatty():
        return text
    return f"\033[2m{text}\033[0m"


def pinned(ctx: Context) -> int:
    import json

    from hermes.store.sessions import SessionFilter

    as_json = bool(getattr(ctx.args, "json", False))
    hint = "No pinned sessions. Pin one with: hermes sessions pin <session_id>"
    rows = _with_reader(ctx, "pinned", lambda r: r.pinned(SessionFilter(exclude_sources=("tool",))),
                        "[]" if as_json else hint)
    if isinstance(rows, int):
        return rows
    if as_json:
        print(json.dumps([{"id": r.id, "title": r.title, "source": r.source, "last_active": r.last_active,
                           "message_count": r.message_count} for r in rows], indent=2))
        return 0
    if not rows:
        print(hint)
        return 0
    now = time.time()
    print(f"{'Title':<32} {'Last Active':<13} {'Src':<9} ID\n" + "─" * 100)
    for r in rows:
        label = (r.title or r.preview or "—")[:30]
        print(f"{label:<32} {relative_time(r.last_active, now):<13} {r.source or '-':<9} {r.id}")
    return 0


# --- changes: rename, pin, delete ------------------------------------------------------------------

def rename(ctx: Context) -> int:
    from hermes.store.sessions import TitleRefused

    title = " ".join(ctx.args.title)

    def act(store: SessionStore) -> int:
        sid = store.resolve_id(ctx.args.session_id)
        if not sid:
            return _not_found(ctx.args.session_id)
        if not title.strip():  # an empty title shows as "—"; a newline breaks the list's rows
            print("Error: title cannot be empty or whitespace-only.")
            return 1
        if "\n" in title or "\r" in title:
            print("Error: title cannot contain newlines.")
            return 1
        try:
            if not store.rename(sid, title):
                return _not_found(ctx.args.session_id)
        except TitleRefused as refused:
            print(f"Error: {refused}")
            return 1
        print(f"Session '{sid}' renamed to: {title}")
        return 0

    return _with_store(ctx, "rename", act)


def pin(ctx: Context) -> int:
    return _pin(ctx, True)


def unpin(ctx: Context) -> int:
    return _pin(ctx, False)


def _pin(ctx: Context, pinning: bool) -> int:
    def act(store: SessionStore) -> int:
        failures = 0
        for raw in ctx.args.session_ids:
            sid = store.resolve_id(raw)
            if sid and store.set_pinned(sid, pinning):
                found = store.row(sid)
                title = found[0] if found else None
                print(f"{'Pinned' if pinning else 'Unpinned'} session '{sid}'.{f'  ({title})' if title else ''}")
            else:
                failures += _not_found(raw)
        return 1 if failures else 0

    return _with_store(ctx, "pin" if pinning else "unpin", act)


def delete(ctx: Context) -> int:
    def act(store: SessionStore) -> int:
        sid = store.resolve_id(ctx.args.session_id)
        if not sid:
            return _not_found(ctx.args.session_id)
        blocker = store.delete_blocker(sid) or _plugin_hooks(ctx)
        if blocker:
            raise NotBuilt(f"hermes sessions delete of {blocker}")
        found = store.row(sid)
        note = " (this session is PINNED)" if found and found[1] else ""
        if not ctx.args.yes:
            refused = _confirm(f"Delete session '{sid}'{note} and all its messages? [y/N] ")
            if refused is not None:
                return refused
        elif note:
            print(f"Warning: deleting a pinned session '{sid}'.")
        if not store.delete(sid, time.time()):
            return _not_found(ctx.args.session_id)
        _remove_transcripts(ctx.home.path / "sessions", sid)
        print(f"Deleted session '{sid}'.")
        return 0

    return _with_store(ctx, "delete", act)


def _with_store(ctx: Context, action: str, use: Callable[[SessionStore], int]) -> int:
    import sqlite3

    from hermes.store.db import SchemaMismatch
    from hermes.store.sessions import SessionStore, Unsupported, open_state

    try:
        db = open_state(ctx.home.path)
    except SchemaMismatch:
        raise NotBuilt(f"hermes sessions {action} on a state.db from another schema version") from None
    except sqlite3.Error as error:
        print("Could not open your session history database. "
              "Run: hermes sessions repair to fix it (a backup is made first).")
        print(f"Details: {error}")
        return 1
    try:
        return use(SessionStore(db))
    except Unsupported as missing:
        raise NotBuilt(f"hermes sessions {action} of {missing}") from None
    finally:
        db.close()


def _not_found(session_id: str) -> int:
    print(f"No session '{session_id}'. Run: hermes sessions list to find the id.")
    return 1


def _confirm(prompt: str) -> int | None:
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


def _plugin_hooks(ctx: Context) -> str | None:
    """Installed plugins hear about deletes; this build has no plugin hooks yet."""
    plugins = ctx.home.path / "plugins"
    return "sessions in a profile with plugins" if plugins.is_dir() and any(plugins.iterdir()) else None


def _remove_transcripts(directory: Path, session_id: str) -> None:
    """The files a deleted session leaves under sessions/: its transcripts, its legacy snapshot and
    its request dumps (a snapshot can hold secrets in plain text)."""
    names = [f"{session_id}.json", f"{session_id}.jsonl", f"session_{session_id}.json"]
    prefix = f"request_dump_{session_id}_"
    with contextlib.suppress(OSError):
        names += [n for n in os.listdir(directory) if n.startswith(prefix) and n.endswith(".json")
                  and len(n) > len(prefix) + len(".json") - 1]
    for name in names:
        try:
            (directory / name).unlink(missing_ok=True)
        except OSError:
            continue
