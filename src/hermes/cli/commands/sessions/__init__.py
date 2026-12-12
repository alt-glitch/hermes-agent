"""`hermes sessions`: the session history in this profile's `state.db`.

Commands that only look (`list`, `stats`) open the file read-only: a profile that never chatted
reports an empty history and keeps no `state.db`.
"""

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
    from hermes.cli.table.sessions import (
        SessionsDelete,
        SessionsExport,
        SessionsList,
        SessionsPin,
        SessionsPinned,
        SessionsRename,
        SessionsUnpin,
    )
    from hermes.store.sessions import ListedSession, SessionReader, SessionStore


def main(ctx: Context[object]) -> int:
    """Bare `hermes sessions`: the picker on a terminal, else the list."""
    if sys.stdin.isatty() and sys.stdout.isatty():
        raise NotBuilt("hermes sessions (the interactive picker)")
    from hermes.cli.context import Context
    from hermes.cli.table.sessions import SessionsList

    return list_sessions(Context(ctx.invocation, ctx.home, ctx.environ, SessionsList.defaults(), ctx.config_ignored))


def list_sessions(ctx: Context[SessionsList]) -> int:
    from hermes.store.sessions import AUTOMATED_SOURCES, SessionFilter

    args = ctx.args
    source, show_all = args.source, args.all
    limit = args.limit
    excluded = () if show_all else ("tool",) if source else AUTOMATED_SOURCES
    admit = SessionFilter(sources=(source,) if source else None, exclude_sources=excluded,
                          min_messages=0 if show_all or source else 1)
    probe = limit + 1 if limit > 0 else limit  # one row past the cap says whether the list was cut
    found = _with_reader(ctx, "list", lambda reader: reader.list_conversations(admit, probe))
    if isinstance(found, int):
        return found
    truncated = 0 < limit < len(found)
    rows = found[:limit] if truncated else found
    needle = (args.workspace or "").strip()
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


def stats(ctx: Context[object]) -> int:
    from hermes.store.sessions import SessionFilter

    def report(reader: SessionReader) -> list[str]:
        lines = [f"Total sessions: {reader.count(SessionFilter(listable_only=False))}",
                 f"Total messages: {reader.message_total()}"]
        for source in ("cli", "telegram", "discord", "whatsapp", "slack"):
            count = reader.count(SessionFilter(sources=(source,), listable_only=False))
            if count > 0:
                lines.append(f"  {source}: {count} sessions")
        path = ctx.home.path / "state.db"
        if path.exists():
            lines.append(f"Database size: {path.stat().st_size / (1024 * 1024):.1f} MB")
        return lines

    found = _with_reader(ctx, "stats", report, "Total sessions: 0\nTotal messages: 0")
    if isinstance(found, int):
        return found
    print("\n".join(found))
    return 0


def export(ctx: Context[SessionsExport]) -> int:
    """`hermes sessions export`: a JSONL backup of one session, a selection, or every session."""
    from hermes.cli.commands.sessions import jsonl_export

    jsonl_export.refuse_unbuilt(ctx.args)
    return _with_reader(ctx, "export", lambda reader: jsonl_export.run(ctx, reader))


def _with_reader[T](ctx: Context[object], action: str, use: Callable[[SessionReader], T],
                    empty: str = "No sessions found.") -> T | int:
    """*use* applied to a read-only reader; the exit code when there is nothing to read (*empty* said)."""
    import sqlite3

    from hermes.store.sessions import Unsupported, inspect_history

    try:
        with inspect_history(ctx.home.path) as reader:
            if reader is None:
                print(empty)
                return 0
            return use(reader)
    except sqlite3.Error as error:
        print("Could not open your session history database. "
              "Run: hermes sessions repair to fix it (a backup is made first).")
        print(f"Details: {error}")
        return 1
    except Unsupported as missing:
        raise NotBuilt(f"hermes sessions {action} over {missing}") from None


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
        from hermes.slash import relative_time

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


def _dim(text: str, environ: Mapping[str, str]) -> str:
    if environ.get("NO_COLOR") is not None or environ.get("TERM") == "dumb" or not sys.stdout.isatty():
        return text
    return f"\033[2m{text}\033[0m"


def pinned(ctx: Context[SessionsPinned]) -> int:
    import json

    from hermes.store.sessions import SessionFilter

    as_json = ctx.args.json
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
    from hermes.slash import relative_time

    now = time.time()
    print(f"{'Title':<32} {'Last Active':<13} {'Src':<9} ID\n" + "─" * 100)
    for r in rows:
        label = (r.title or r.preview or "—")[:30]
        print(f"{label:<32} {relative_time(r.last_active, now):<13} {r.source or '-':<9} {r.id}")
    return 0


# --- changes: rename, pin, delete ------------------------------------------------------------------

def rename(ctx: Context[SessionsRename]) -> int:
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


def pin(ctx: Context[SessionsPin]) -> int:
    return _pin(ctx, True)


def unpin(ctx: Context[SessionsUnpin]) -> int:
    return _pin(ctx, False)


def _pin(ctx: Context[SessionsPin] | Context[SessionsUnpin], pinning: bool) -> int:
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


def delete(ctx: Context[SessionsDelete]) -> int:
    def act(store: SessionStore) -> int:
        sid = store.resolve_id(ctx.args.session_id)
        if not sid:
            return _not_found(ctx.args.session_id)
        targets = store.deletion_scope(sid)
        blocker = _plugin_hooks(ctx)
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
        if not store.delete(sid, time.time(), expected=targets):
            return _not_found(ctx.args.session_id)
        _remove_transcripts(ctx.home.path / "sessions", store, set(targets))
        print(f"Deleted session '{sid}'.")
        return 0

    return _with_store(ctx, "delete", act)


def _with_store(ctx: Context[object], action: str, use: Callable[[SessionStore], int]) -> int:
    import sqlite3

    from hermes.store.sessions import DeleteRefused, SessionStore, Unsupported, open_state

    try:
        db = open_state(ctx.home.path)
    except sqlite3.Error as error:
        print("Could not open your session history database. "
              "Run: hermes sessions repair to fix it (a backup is made first).")
        print(f"Details: {error}")
        return 1
    try:
        return use(SessionStore(db))
    except DeleteRefused as changed:
        print(changed)
        return 1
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


def _plugin_hooks(ctx: Context[object]) -> str | None:
    """Installed plugins hear about deletes; this build has no plugin hooks yet."""
    plugins = ctx.home.path / "plugins"
    return "sessions in a profile with plugins" if plugins.is_dir() and any(plugins.iterdir()) else None


def _remove_transcripts(directory: Path, store: SessionStore, removed: set[str]) -> None:
    """Match literal names in sessions/ only. A legacy snapshot or dump can also name a
    surviving session (ids can contain underscores), so check every plausible owner."""
    if directory.is_symlink():
        return
    try:
        files = list(directory.iterdir())
    except OSError:
        return
    for path in files:
        if path.suffix not in (".json", ".jsonl"):
            continue
        stem = path.stem
        owners = {stem}
        if path.suffix == ".json":
            if stem.startswith("session_"):
                owners.add(stem.removeprefix("session_"))
            if stem.startswith("request_dump_"):
                dump = stem.removeprefix("request_dump_")
                owners.update(dump[:i] for i, c in enumerate(dump) if c == "_")
        if removed.intersection(owners) and not any(store.row(owner) for owner in owners):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
