"""One recall call over one store: lineage and live-context rules, and the read, scroll and
browse shapes."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from hermes.tools.registry.dispatch import tool_error
from hermes.tools.knowledge.session_search.state_db import Hit, Meta, Reader, Row, Stored
from hermes.tools.knowledge.session_search.shaping import Shaper, is_compaction, text_of

HIDDEN_SOURCES = ("kanban", "subagent", "tool")   # integrations and delegate runs are not the user's history
# /new, resets and idle/daily expiry end a session without carrying its transcript forward.
_BOUNDARY_END_REASONS = frozenset({"session_reset", "session_switch", "idle", "daily", "suspended",
                                   "resume_pending_expired", "new_session"})
_READ_CAP, _READ_HEAD, _READ_TAIL = 2000, 20, 10
_SCROLL_TOOL_CAP, _SCROLL_TEXT_CAP = 1500, 8000
_BOOKEND_CAP, _WINDOW_CAP = 1200, 4000
RESUME_HINT = ("To resume one: `hermes --resume <session_id>`; it opens the latest continuation, so any session_id "
               "from its lineage works.")
_SCROLL_HINT = ("Scroll forward: re-call with around_message_id = the LAST message's id; backward: the FIRST message's "
                "id (the boundary message repeats as an orientation marker). messages_before/messages_after < window "
                "means you've hit that end of the session.")
_RELATIVE = re.compile(r"^(\d+)\s*(h|d|w)$", re.IGNORECASE)
_UNIT_SECONDS = {"h": 3600, "d": 86400, "w": 604800}
ENTRY_KEYS = ("session_id", "when", "source", "model", "title", "matched_role", "match_message_id", "snippet",
              "bookend_start", "messages", "bookend_end", "messages_before", "messages_after", "detail")


def fail(message: str) -> str:
    return tool_error(message, success=False)


def time_bound(value: Any) -> int | None:
    """An ISO date or datetime (naive is UTC; a date is its midnight), or `7d` / `24h` / `2w` ago."""
    if value is None or not (text := str(value).strip()):
        return None
    if relative := _RELATIVE.match(text):
        return int(time.time()) - int(relative.group(1)) * _UNIT_SECONDS[relative.group(2).lower()]
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError(f"invalid time bound: {value!r} (expected ISO date/datetime like 2026-07-01, or a relative "
                         "duration like 7d, 24h, 2w)") from None
    return int((parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp())


def started(value: Any) -> int | None:
    """`sessions.started_at` as unix seconds (a number, or ISO text in old rows); None when unusable."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        try:
            return time_bound(value)
        except ValueError:
            return None


def clamp(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(lo, min(number, hi))


def entry(lineage_root: str | None, fields: dict[str, Any]) -> dict[str, Any]:
    """A discovery result in its key order; `parent_session_id` names the lineage root of a hit in a child."""
    out = {k: fields[k] for k in ENTRY_KEYS}
    if lineage_root and lineage_root != out["session_id"]:
        out["parent_session_id"] = lineage_root
    return out


@dataclass(frozen=True, slots=True)
class Recall:
    db: Reader
    shape: Shaper
    current: str | None    # the asking session; None when reading another profile
    profile: str           # the profile named in every `link`

    def ok(self, **payload: Any) -> str:
        return json.dumps({"success": True, **payload}, ensure_ascii=False)

    def link(self, session_id: str) -> str:
        return f"@session:{self.profile}/{session_id}" if self.profile else f"@session:{session_id}"

    def meta_block(self, meta: Meta) -> dict[str, Any]:
        return {"when": self.shape.when(meta.started_at), "source": meta.source, "model": meta.model,
                "title": self.shape.strict(meta.title)}

    # --- lineage and live context -----------------------------------------------------------------

    def root(self, session_id: str) -> tuple[str, bool]:
        """The parent chain's root, and whether a compression hop lies on the way (the parent was
        summarised away, unlike a delegation parent, whose child it still sees)."""
        seen: set[str] = set()
        current, compressed = session_id, False
        while current and current not in seen:
            seen.add(current)
            meta = self.db.meta(current)
            compressed = compressed or (meta is not None and meta.end_reason == "compression")
            if meta is None or not meta.parent:
                break
            current = meta.parent
        return current, compressed

    def same_lineage(self, a: str, b: str) -> bool:
        root = self.root(a)[0]
        return bool(root) and root == self.root(b)[0]

    def left_live(self, session_id: str) -> bool:
        """The transcript left everyone's live context: summarised into a child, or ended by a reset."""
        meta = self.db.meta(session_id) if session_id else None
        reason = meta.end_reason if meta is not None else None
        return reason == "compression" or reason in _BOUNDARY_END_REASONS

    def in_live_context(self, state: Stored | None, session_id: str) -> bool:
        """The row is still in the asking session's context. Same-lineage history that left it
        (archived rows, compression-ended parents, reset predecessors) is recall; a rewound row never is."""
        assert self.current is not None
        if not self.same_lineage(session_id, self.current) or (state is not None and state.left_live):
            return False
        return (state is not None and not state.active) or not self.left_live(session_id)

    def search_echo(self, hit: Hit) -> bool:
        """A text-less assistant row whose calls are only recall lookups holds the words because an
        earlier turn searched for them, not because it did the work."""
        if hit.role != "assistant":
            return False
        row = self.db.message(hit.id)
        if row is None or text_of(row.content).strip() or not row.tool_calls:
            return False
        return all(_recall_only(call) for call in row.tool_calls)

    # --- shapes -----------------------------------------------------------------------------------

    def read(self, session_id: str) -> str | None:
        """The whole session, or its head and tail; None when there is no such session."""
        meta = self.db.meta(session_id)
        if meta is None:
            return None
        try:
            rows = self.db.transcript(session_id)
        except sqlite3.Error as error:
            return fail(f"failed to load session: {error}")
        shaped = [self.shape.message(m, cap=_READ_CAP) for m in rows]
        total, truncated = len(shaped), len(shaped) > _READ_HEAD + _READ_TAIL
        note = {"message": f"Session has {total} messages; showing first {_READ_HEAD} + last {_READ_TAIL}. Pass "
                           "around_message_id (any id above) to scroll the middle."} if truncated else {}
        return self.ok(mode="read", session_id=session_id, link=self.link(session_id),
                       session_meta=self.meta_block(meta), message_count=total, truncated=truncated,
                       messages=shaped[:_READ_HEAD] + shaped[-_READ_TAIL:] if truncated else shaped, **note)

    def read_scoped(self, session_id: str, profile: Any) -> str:
        """A miss is a miss: profiles are separate stores, so a bare id is never looked up in another
        profile's file; the error says how to name one."""
        found = self.read(session_id)
        if found is not None:
            return found
        if profile:
            return fail(f"session_id not found: {session_id}")
        return fail(f"session_id not found in this profile: {session_id}. If it belongs to another profile, pass "
                    "profile=<name> (or the @session:<profile>/<id> link).")

    def scroll(self, session_id: str, around: Any, window: Any) -> str:
        try:
            anchor = int(around)
        except (TypeError, ValueError):
            return fail("scroll requires integer around_message_id")
        size = clamp(window, 5, 1, 20)
        state = self.db.stored(anchor)
        owner = state.session_id if state else None
        if self.current and self.in_live_context(state, owner or session_id):
            return fail("scroll rejected: anchor lives in the current session lineage (already in your active context)")
        meta = self.db.meta(session_id)
        if meta is None:
            return fail(f"session_id not found: {session_id}")
        view = self.db.around(session_id, anchor, size)
        extra: dict[str, str] = {}
        if not view.rows and owner and owner != session_id and self.same_lineage(session_id, owner):
            rebound = self.db.around(owner, anchor, size)
            if rebound.rows:  # a parent's id paired with a message of its continuation
                extra["warning"] = f"around_message_id {anchor} lives in {owner} (child of {session_id}); rebound " \
                                   "transparently"
                view, session_id, meta = rebound, owner, self.db.meta(owner) or meta
        if not view.rows and (nearest := self.db.nearest(session_id, anchor)) is not None and not (
                self.current and self.in_live_context(self.db.stored(nearest), session_id)):
            # Ids grow across sessions, so a guessed id still names a position in this one.
            snapped = self.db.around(session_id, nearest, size)
            if snapped.rows:
                extra["warning"] = f"around_message_id {anchor} is not in {session_id}; scrolled to its nearest " \
                                   f"message, {nearest}"
                anchor, view = nearest, snapped
        if not view.rows:
            return fail(f"around_message_id {anchor} not in session_id {session_id}")
        messages = [self.shape.message(m, anchor=anchor, anchor_args=None, cap=None if m.id == anchor else
                                       _SCROLL_TOOL_CAP if m.role == "tool" else _SCROLL_TEXT_CAP) for m in view.rows]
        return self.ok(mode="scroll", session_id=session_id, around_message_id=anchor,
                       session_meta=self.meta_block(meta), window=size, messages=messages,
                       messages_before=view.before, messages_after=view.after, hint=_SCROLL_HINT, **extra)

    def browse(self, limit: int) -> str:
        try:
            listed = self.db.browse(limit + 15, HIDDEN_SOURCES)  # spare rows for the ones skipped below
        except sqlite3.Error as error:
            return fail(f"Failed to list recent sessions: {error}")
        root, compressed = self.root(self.current) if self.current else (None, False)
        # A compression root was summarised into the live child; a reset root was not.
        hidden = {self.current, root if compressed else None}
        results = [{"session_id": s.session_id, "link": self.link(s.session_id),
                    "title": self.shape.strict(s.title) or None, "source": s.source, "started_at": s.started_at,
                    "last_active": s.last_active, "message_count": s.message_count,
                    "preview": self.shape.preview(s.first_user)}
                   for s in [s for s in listed if s.session_id not in hidden][:limit]]
        return self.ok(mode="browse", results=results, count=len(results), message=(
            f"Showing {len(results)} most recent sessions. Pass a query= to search, or session_id+around_message_id "
            "to scroll. " + RESUME_HINT))

    # --- discovery results ------------------------------------------------------------------------

    def hydrate(self, lineage_root: str, hit: Hit, full: bool) -> dict[str, Any] | None:
        """A discovery result around one matched row; `when` and `title` come from the session that
        holds the row, which in a long gateway lineage can be months newer than its root."""
        session_id = hit.session_id or lineage_root
        try:
            view = self.db.anchored(session_id, hit.id)
        except sqlite3.Error:
            return None
        meta = self.db.meta(session_id) or self.db.meta(lineage_root)
        anchor = next((m for m in view.rows if m.id == hit.id), None)
        derived, when = self.shape.message, (meta.started_at if meta else None) or hit.session_started
        return entry(lineage_root, {
            "session_id": session_id, "when": self.shape.when(when),
            "source": (meta and meta.source) or hit.source, "model": (meta and meta.model) or hit.model or "unknown",
            "title": self.shape.strict(meta.title if meta else None) or None, "matched_role": hit.role,
            "match_message_id": hit.id, "snippet": self.shape.snippet(hit.snippet, anchor),
            "bookend_start": self.bookend(view.start) if full else [],
            "messages": [derived(m, anchor=hit.id, cap=_WINDOW_CAP, derived=True) for m in view.rows
                         if full or m.id == hit.id],
            "bookend_end": self.bookend(view.end) if full else [],
            "messages_before": view.before, "messages_after": view.after, "detail": "full" if full else "compact"})

    def bookend(self, rows: tuple[Row, ...]) -> list[dict[str, Any]]:
        return [self.shape.message(m, cap=_BOOKEND_CAP, derived=True) for m in rows if not is_compaction(m.content)]

    def payload(self, query: str, detail: str, results: list[dict[str, Any]], **extra: Any) -> str:
        """A discovery answer; a background index rebuild is disclosed, so thin results are not read
        as ground truth."""
        rebuild = self.db.rebuild()
        note = {} if rebuild is None else {"index_rebuild": {"percent": _percent(*rebuild),
                                                             "note": _rebuild_note(*rebuild)}}
        return self.ok(mode="discover", query=query, detail=detail, results=results, count=len(results), **extra,
                       **note)


def _percent(indexed: int, total: int) -> int:
    return min(100, int(100 * indexed / total))


def _rebuild_note(indexed: int, total: int) -> str:
    return (f"The search index is rebuilding in the background ({_percent(indexed, total)}% done, "
            f"{indexed:,} of {total:,} messages). Results from older messages may be incomplete until it finishes.")


_RECALL_TOOLS = frozenset({"session_search", "tool_search"})


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def _recall_only(call: Any) -> bool:
    """A recall lookup, or a `tool_call` bridge whose nested calls all are (it also runs real work)."""
    fn = call.get("function") if isinstance(call, dict) else None
    name = fn.get("name") if isinstance(fn, dict) else None
    if not isinstance(name, str) or not isinstance(fn, dict):
        return False
    if name in _RECALL_TOOLS:
        return True
    if name != "tool_call":
        return False
    try:
        args = _json(fn.get("arguments"))
        nested = _json(args.get("calls")) if isinstance(args, dict) else None
    except (TypeError, ValueError):
        return False
    return isinstance(nested, list) and bool(nested) and all(
        isinstance(inner, dict) and inner.get("name") in _RECALL_TOOLS for inner in nested)
