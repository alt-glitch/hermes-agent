"""`Plugin.sessions`: read-only facts about the profile's stored sessions, for plugin code, and one write.

Every read opens `state.db` read-only and answers None or empty when the database is missing, locked or of
another schema, so a plugin's read can never stop a launch or a tool call (hermes-tern's rule). A
conversation's lineage is the store's own rule (`hermes.store.lineage`).

(API 1.6) `record` files a delivery the plugin made (main's mobile connector stored each push or cron delivery as
a session of one assistant row so the phone could open the whole text: push/adapter.py `_store_delivery`).
"""

import contextlib
import json
import sqlite3
import time
from collections.abc import Generator, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from hermes_plugin import PluginError, SessionFacts

from hermes.core import ids, worktrees
from hermes.store import lineage
from hermes.store.admissions import CRON_OWNER
from hermes.store.queries import Archived, Hidden, SessionQuery, Sources, select
from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionFilter, SessionStore, TitleRefused, open_state, resolve_id

AUTOMATED = ("cron", "webhook", "msgraph_webhook")  # the sources of runs nobody typed into (`main`'s list)


class StoredSessions:
    def __init__(self, home_path: Path, *, profile: str = "default", sources: tuple[str, ...] = ()) -> None:
        self.home_path = home_path
        self.db = home_path / "state.db"
        self.profile = profile
        self.sources = sources   # what `record` may file a session as: "cron" and the plugin's platform names

    @contextlib.contextmanager
    def _conn(self) -> Generator[sqlite3.Connection]:
        conn = sqlite3.connect(f"{self.db.resolve().as_uri()}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _read(self, query: str, args: Sequence[Any] = ()) -> list[sqlite3.Row]:
        if not self.db.is_file():
            return []
        try:
            with self._conn() as conn:
                return conn.execute(query, tuple(args)).fetchall()
        except sqlite3.Error:
            return []

    def get(self, session_id: str) -> SessionFacts | None:
        rows = self._read("SELECT id, source, created_source, title, cwd, parent_session_id, started_at,"
                          " model_config FROM sessions WHERE id = ?", (session_id,))
        if not rows:
            return None
        row = rows[0]
        config = _json(row["model_config"])
        parent = row["parent_session_id"] or ""
        delegated = bool(parent) and (config.get("_delegate_from") == parent or row["source"] == "tool")
        runs = self._read("SELECT payload_json FROM session_admissions WHERE target_session_id = ? AND"
                          " principal_id = ?", (session_id, CRON_OWNER))
        job = _json(runs[0]["payload_json"]).get("job_id") if runs else ""
        return SessionFacts(id=row["id"], source=row["source"] or "", title=row["title"] or "",
                            cwd=row["cwd"] or "", parent=parent, delegated=delegated,
                            client=row["created_source"] or "", started_at=float(row["started_at"] or 0.0),
                            cron_job=job if isinstance(job, str) else "")

    def lineage(self, session_id: str) -> tuple[str, ...]:
        rows = self._read(f"WITH RECURSIVE {lineage.CONVERSATION} SELECT s.id FROM conversation c"
                          " JOIN sessions s ON s.id = c.id ORDER BY s.started_at, s.id", (session_id,))
        return tuple(r["id"] for r in rows) or ((session_id,) if session_id else ())

    def delegator(self, session_id: str) -> str:
        seen = {session_id}
        current = session_id
        while (facts := self.get(current)) is not None and facts.delegated and facts.parent not in seen:
            seen.add(facts.parent)
            current = facts.parent
        return current

    def resolve(self, name_or_id: str) -> str | None:
        if not name_or_id or not self.db.is_file():
            return None
        try:
            with self._conn() as conn:
                found = resolve_id(conn, name_or_id)
                if found is None:
                    row = conn.execute("SELECT id FROM sessions WHERE title = ? ORDER BY started_at DESC",
                                       (name_or_id,)).fetchone()
                    found = row["id"] if row else None
                if found is None:
                    return None
                tip = conn.execute(f"WITH RECURSIVE {lineage.CONVERSATION} SELECT s.id FROM conversation c"
                                   " JOIN sessions s ON s.id = c.id ORDER BY s.started_at DESC, s.id DESC",
                                   (found,)).fetchone()
                return tip["id"] if tip else found
        except sqlite3.Error:
            return None

    def silent_runs(self, *, limit: int = 1000) -> tuple[str, ...] | None:
        """The newest automated runs whose last conversation row is a reply Hermes did not deliver because it
        was a silence marker (`hermes.tools.scheduling.replies.silent`, the rule the cron and webhook lanes use)."""
        from hermes.tools.scheduling.replies import silent

        if not self.db.is_file():
            return ()
        found = []
        try:
            with self._conn() as conn:
                runs = conn.execute(f"SELECT id FROM sessions WHERE source IN ({','.join('?' * len(AUTOMATED))}) "
                                    "ORDER BY started_at DESC, id DESC LIMIT ?", (*AUTOMATED, max(0, limit)))
                for (run,) in runs.fetchall():
                    last = conn.execute("SELECT role, content FROM messages WHERE session_id = ? AND role IN "
                                        "('user', 'assistant', 'tool') ORDER BY id DESC LIMIT 1", (run,)).fetchone()
                    if last is not None and last["role"] == "assistant" and silent(str(last["content"] or "")):
                        found.append(run)
        except sqlite3.Error:
            return None
        return tuple(found)

    def record(self, source: str, title: str, text: str) -> str:
        return _record(self, source, title, text)

    def latest(self, sources: Sequence[str] = (), *, workspace: Path | None = None,
               resumable: bool = False) -> str | None:
        """Surface and visibility are independent. Only interactive resume needs a listable chat."""
        if not self.db.is_file():
            return None
        scope = worktrees.workspace(workspace.resolve()) if workspace is not None else None
        limit = 1 if scope is None else 2**62
        if resumable:
            q = SessionFilter(sources=tuple(sources), min_messages=1).query(limit=limit)
        else:
            selected = Sources(tuple(sources), local=True) if sources else Sources((), exclude=True)
            q = SessionQuery(filters=(selected, Hidden(None), Archived(None)), limit=limit)
        try:
            with self._conn() as conn:
                found = select(conn, q).ids
                if scope is not None:
                    folders = conn.execute(
                        "SELECT id, git_repo_root, cwd FROM sessions WHERE id IN (SELECT value FROM json_each(?))",
                        (json.dumps(found),))
                    local = {sid for sid, root, cwd in folders if _here(scope, _folder(root), _folder(cwd))}
                    found = tuple(sid for sid in found if sid in local)
        except (OSError, sqlite3.Error):
            return None
        return self.resolve(found[0]) if found else None


def _folder(raw: object) -> Path | None:
    return Path(raw) if isinstance(raw, str) and raw else None


def _here(scope: Path, root: Path | None, cwd: Path | None) -> bool:
    if root is not None:
        return root == scope
    if cwd is None:
        return False
    return cwd == scope or (cwd.is_relative_to(scope) and worktrees.workspace(cwd) == scope)


def _json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        with contextlib.suppress(ValueError):
            value = json.loads(raw)
            return value if isinstance(value, dict) else {}
    return {}


def _default_title(source: str) -> str:
    return "Scheduled delivery" if source == "cron" else "Push delivery"   # main's words


def _record(sessions: StoredSessions, source: str, title: str, text: str) -> str:
    """A new stored session of *source* holding *text* as one assistant row, titled *title* (main's default
    words when empty; untitled when the store refuses the title, as main: a title never costs the delivery)."""
    if source not in sessions.sources:
        allowed = ", ".join(sessions.sources) or "none"
        raise PluginError(f"sessions.record: source {source!r} is not one this plugin may file (use one of: "
                          f"{allowed})")
    now = time.time()
    session_id = ids.new_session_id(datetime.fromtimestamp(now))
    row = SessionRecord(id=session_id, source=source, model="", started_at=now, cwd=None,
                        profile_name=sessions.profile, user_id=None, system_prompt="", tool_surface="",
                        billing_provider="", billing_base_url="")
    try:
        db = open_state(sessions.home_path)
    except (OSError, sqlite3.Error) as failed:
        raise PluginError(f"sessions.record: the session store cannot be opened ({failed})") from None
    try:
        store = SessionStore(db)
        store.create(row, MessageRecord(role="assistant", content=text, timestamp=now))
        with contextlib.suppress(TitleRefused):   # a title the store refuses (taken, unprintable) leaves it untitled
            store.rename(session_id, title.strip() or _default_title(source))
    except sqlite3.Error as failed:
        raise PluginError(f"sessions.record: the session could not be stored ({failed})") from None
    finally:
        db.close()
    return session_id
