"""The stored sessions `hermes --tui` names and reports on, read-only: the newest TUI session (else
the newest chat, as `hermes -c` finds it), a session named by id or title, a resumed session's
recorded directory, and the resume epilogue printed after the UI exits."""

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.repl.launch import Launch, Mode, Options, Target, resolve
from hermes.core.config.layers import effective
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.i18n import Strings
from hermes.store.sessions import SessionFilter, SessionReader, open_state_reader, resolve_id

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable, Mapping

    from hermes.core.home import Home
    from hermes.store.sessions import SessionReader

# A `local-` + 64 hex id prints as its first 22 characters when that prefix names only it.
_SHORT = 22
_TOKENS = ("input", "output", "cache_read", "cache_write", "reasoning")


def profile_config(home: Path, environ: Mapping[str, str]) -> Mapping[str, Any]:
    try:
        return ConfigStore(home).load(lookup=environ.get).data
    except (Unreadable, OSError, ValueError):
        return effective({}, lookup=environ.get)


def latest(home: Path, cwd: Path) -> str | None:
    """The newest TUI session started in *cwd*'s workspace, else anywhere; else the newest chat
    `hermes -c` would continue."""
    return latest_tui(home, cwd) or _resolved(home, continue_name=True, cwd=cwd)


def named(home: Path, name: str) -> str | None:
    """The session *name* is the id, unique id prefix or title of, as `--resume NAME` finds it."""
    return _resolved(home, resume=name, cwd=Path.cwd())


def restore_cwd(home: Path, session_id: str) -> None:
    """Start where the resumed session ran (main's lines say which way it went)."""
    recorded = _query(home, lambda conn: conn.execute("SELECT cwd FROM sessions WHERE id = ?",
                                                      (session_id,)).fetchone())
    saved = ((recorded[0] if recorded else None) or "").strip()
    if not saved:
        return
    if not os.path.isdir(saved):
        print(f"⚠ session's recorded dir is gone ({saved}); staying in {os.getcwd()}")
    elif os.path.realpath(saved) != os.path.realpath(os.getcwd()):
        os.chdir(saved)
        print(f"↪ restored workspace dir: {saved}")


def epilogue(home: Home, environ: Mapping[str, str], session_id: str | None) -> None:
    """main's lines after the UI exits: how to resume, the id, title, messages and tokens; nothing
    for a session that is not stored or has no messages. With no session named, the newest TUI
    session is reported, as main does."""
    target = session_id or latest_tui(home.path, Path.cwd())
    if not target:
        return
    try:
        facts = _query(home.path, lambda conn: _facts(conn, target))
    except Exception:  # the epilogue never fails the launch
        return
    if facts is None:
        return
    shown, title, count, tokens = facts

    t = Strings.for_profile(home.path, profile_config(home.path, environ), environ)
    flag = "" if home.profile.is_default else f" -p {home.profile.name}"
    lines = ["", t("cli.session.exit_resume_hint"), f"  hermes --tui --resume {shown}{flag}"]
    if title:
        lines.append(f'  hermes --tui -c "{title}"{flag}')
    lines += ["", f"Session:        {shown}"]
    if title:
        lines.append(f"Title:          {title}")
    lines.append(f"Messages:       {count}")
    lines.append(f"Tokens:         {sum(tokens.values())} (in {tokens['input']}, out {tokens['output']}, "
                 f"cache {tokens['cache_read'] + tokens['cache_write']}, reasoning {tokens['reasoning']})")
    print("\n".join(lines))


def latest_tui(home: Path, cwd: Path) -> str | None:
    def newest(reader: SessionReader) -> str | None:
        listed = reader.list_conversations(SessionFilter(sources=("tui",)), -1)
        workspace = _workspace(cwd)
        here = next((item.id for item in listed if item.workspace == workspace), None)
        return here or (listed[0].id if listed else None)

    return _with_reader(home, newest)


def _facts(conn: sqlite3.Connection, session_id: str) -> tuple[str, str | None, int, dict[str, int]] | None:
    columns = "title, message_count, model_config, " + ", ".join(f"{k}_tokens" for k in _TOKENS)
    row = conn.execute(f"SELECT {columns} FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None or not int(row[1] or 0):
        return None
    title, count = row[0], int(row[1])
    tokens = dict.fromkeys(_TOKENS, 0)
    seen = {session_id}
    while row is not None:  # a /branch child's copied history was billed on its ancestors
        for index, key in enumerate(_TOKENS):
            tokens[key] += int(row[3 + index] or 0)
        parent = _branched_from(row[2])
        if not parent or parent in seen:
            break
        seen.add(parent)
        row = conn.execute(f"SELECT {columns} FROM sessions WHERE id = ?", (parent,)).fetchone()
    return _short(conn, session_id), title, count, tokens


def _branched_from(model_config: str | None) -> str | None:
    try:
        value = json.loads(model_config or "{}").get("_branched_from")
    except (ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and value else None


def _short(conn: sqlite3.Connection, session_id: str) -> str:
    if not session_id.startswith("local-") or len(session_id) <= _SHORT:
        return session_id

    short = session_id[:_SHORT]
    return short if resolve_id(conn, short) == session_id else session_id


def _resolved(home: Path, *, cwd: Path, resume: str | None = None, continue_name: str | bool = False) -> str | None:
    launch = Launch(mode=Mode.REPL, query=None, resume=resume, continue_name=continue_name,
                    create_if_missing=False, options=Options())
    found = resolve(home, launch, cwd)
    return found.session_id if found.target is Target.FOUND else None


def _with_reader[T](home: Path, use: Callable[[SessionReader], T]) -> T | None:
    db = open_state_reader(home)
    if db is None:
        return None
    try:
        return use(SessionReader(db))
    finally:
        db.close()


def _query[T](home: Path, query: Callable[[sqlite3.Connection], T]) -> T | None:
    db = open_state_reader(home)
    if db is None:
        return None
    try:
        return db.read(query)
    finally:
        db.close()


def _workspace(cwd: Path) -> str:
    """The git repo root holding *cwd*, else *cwd* itself (how sessions record their place)."""
    for folder in (cwd, *cwd.parents):
        if (folder / ".git").exists():
            return str(folder)
    return str(cwd)
