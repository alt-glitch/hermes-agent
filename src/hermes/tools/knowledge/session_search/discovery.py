"""Discovery (matching sessions, one result per lineage) and search inside one session's lineage."""
from __future__ import annotations

import heapq
import sqlite3
from dataclasses import dataclass, field, replace
from itertools import islice, zip_longest
from typing import Any

from hermes.tools.knowledge.session_search.state_db import Hit, Scope, Sort
from hermes.tools.knowledge.session_search.query import parse
from hermes.tools.knowledge.session_search.recall import HIDDEN_SOURCES, RESUME_HINT, Recall, entry, fail, started

_DEMOTED_SOURCES = ("cron",)   # scheduled runs repeat vocabulary; under bare BM25 they bury the user's sessions
_SCAN = 300                    # rows read before the per-lineage dedup, well above the sessions returned
_NO_MATCH = ("No matching sessions found. FTS5 ANDs all terms by default — broaden with OR (`alpha OR beta`), "
             "exact-match with quoted phrases, exclude with NOT, or prefix-match with `deploy*`.")
_LINK_HINT = ("When referring the user to a session, write its `link` value verbatim inline mid-sentence (it renders "
              "as a titled link) — never as markdown, in backticks, on its own line, or next to the title/id/date. To "
              "read more around a compact result, scroll: session_search(session_id=..., "
              "around_message_id=match_message_id). " + RESUME_HINT)
_IN_SESSION_HINT = ("Results are matching messages inside this session. To read around one, scroll: "
                    "session_search(session_id=<result session_id>, around_message_id=match_message_id).")


@dataclass(frozen=True, slots=True)
class Search:
    query: str
    roles: tuple[str, ...]
    limit: int
    sort: Sort
    full: bool
    after: int | None
    before: int | None

    @property
    def detail(self) -> str:
        return "full" if self.full else "adaptive"


@dataclass(slots=True)
class _Kept:
    """What the per-lineage pass kept, and the same-lineage rows it hid as live context."""

    sessions: dict[str, Hit | None] = field(default_factory=dict)
    hidden_rows: int = 0
    hidden: dict[str, dict[str, Any]] = field(default_factory=dict)


def rows(recall: Recall, search: Search, limit: int, **narrow: Any) -> list[Hit]:
    """Conversation roles search the word index; tool output, a substring scan of the stored rows.
    A date order merges the two by time; relevance (no score is shared) interleaves them."""
    query = parse(search.query)
    groups = [g for g in ([r for r in search.roles if r != "tool"], [r for r in search.roles if r == "tool"]) if g]
    legs = [recall.db.search(query, Scope(tuple(g), search.after, search.before, **narrow), limit, search.sort)
            for g in groups]
    if search.sort is None:
        merged = (hit for pair in zip_longest(*legs) for hit in pair if hit is not None)
    else:
        merged = heapq.merge(*legs, key=lambda h: (h.timestamp or 0.0, h.id), reverse=search.sort == "newest")
    return list(islice(merged, limit))


def discover(recall: Recall, search: Search, excluded: list[str], relaxed_from: str | None = None) -> str:
    current_root = recall.root(recall.current)[0] if recall.current else None
    excluded_roots = {sid for e in excluded for sid in (e, recall.root(e)[0] or e)}
    title = _title_match(recall, search, current_root, excluded_roots)
    try:
        hits = rows(recall, search, _SCAN, exclude_sources=HIDDEN_SOURCES)
    except sqlite3.Error as error:
        return fail(f"Search failed: {error}")
    hits.sort(key=lambda h: (h.source or "") in _DEMOTED_SOURCES)  # stable: rank order holds within each class
    relaxed = {"relaxed_from": relaxed_from} if relaxed_from is not None else {}
    if not hits and title is None:
        return recall.payload(search.query, search.detail, [], message=_NO_MATCH, **relaxed)
    kept = _Kept()
    if title is not None:
        kept.sessions[title.pop("_lineage_root")] = None
    _keep(recall, hits, search.limit, excluded_roots, current_root, kept)
    # The asking session's own rows (its prompt, the query it just wrote) often hold the only match on
    # every term, and they are skipped above; retry once with any term. The retry's query has OR, so
    # it cannot relax again. Hidden same-lineage rows are an answer of their own.
    any_term = parse(search.query).any_term()
    if not kept.sessions and title is None and not kept.hidden_rows and relaxed_from is None and any_term:
        return discover(recall, replace(search, query=any_term.shown()), excluded, relaxed_from=search.query)
    results = [title] if title is not None else []
    for lineage_root, hit in kept.sessions.items():
        if hit is not None and (found := recall.hydrate(lineage_root, hit, search.full or not results)) is not None:
            results.append(found)
    for result in results:
        result["link"] = recall.link(result["session_id"])
    return recall.payload(search.query, search.detail, results, sessions_searched=len(kept.sessions),
                          **_relaxed_note(relaxed_from), **_hidden_note(kept), link_hint=_LINK_HINT)


def _keep(recall: Recall, hits: list[Hit], limit: int, excluded: set[str], current_root: str | None,
          kept: _Kept) -> None:
    """The first surviving row of each lineage, up to `limit` lineages. A row of the asking lineage
    is skipped while it is live context, unless its transcript left it (a compression-ended or reset
    predecessor, an archived row of the asking session); an unended predecessor's rows are counted
    so the answer can say they were hidden."""
    for hit in hits:
        if len(kept.sessions) >= limit:
            break
        lineage = recall.root(hit.session_id)[0]
        if hit.session_id in excluded or lineage in excluded:
            continue
        state = recall.db.stored(hit.id)
        archived = state is not None and state.left_live
        if current_root and lineage == current_root and not (recall.left_live(hit.session_id) or archived):
            if hit.session_id != recall.current and not recall.search_echo(hit):
                kept.hidden_rows += 1
                if hit.session_id not in kept.hidden:
                    meta = recall.db.meta(hit.session_id)
                    kept.hidden[hit.session_id] = {
                        "session_id": hit.session_id, "end_reason": meta.end_reason if meta else None,
                        "last_activity": recall.shape.when(meta.last_activity_at if meta else None)}
            continue
        if recall.current and hit.session_id == recall.current and not archived:
            continue
        if lineage not in kept.sessions and recall.search_echo(hit):
            continue
        kept.sessions.setdefault(lineage, hit)


def _relaxed_note(relaxed_from: str | None) -> dict[str, Any]:
    if relaxed_from is None:
        return {}
    return {"relaxed_from": relaxed_from,
            "message": "No other session matched every term; showing sessions that match any term."}


def _hidden_note(kept: _Kept) -> dict[str, Any]:
    if not kept.hidden_rows:
        return {}
    return {"hidden_same_lineage": {"count": kept.hidden_rows, "sessions": list(kept.hidden.values()), "note": (
        f"{kept.hidden_rows} matching message(s) in {len(kept.hidden)} same-lineage session(s) were hidden because "
        "they are still treated as live context (unended). This can be a gateway session whose end-write was lost. "
        "To read one anyway, pass only its session_id: session_search(session_id=...).")}}


def _title_match(recall: Recall, search: Search, current_root: str | None,
                 excluded: set[str]) -> dict[str, Any] | None:
    """A discovery result for a session whose title the query names (models often quote it)."""
    title_query = search.query.strip().strip("`'\"")
    session_id = recall.db.by_title(title_query) if title_query else None
    if not session_id:
        return None
    lineage = recall.root(session_id)[0]
    if current_root and lineage == current_root and not recall.left_live(session_id):
        return None
    meta = recall.db.meta(session_id) or recall.db.meta(lineage)
    if meta is not None and meta.source in HIDDEN_SOURCES:
        return None
    root_meta = recall.db.meta(lineage) or recall.db.meta(session_id)
    window_ok = _in_window(started(root_meta.started_at if root_meta else None), search.after, search.before)
    if {session_id, lineage} & excluded or not window_ok:
        return None
    return {**_title_entry(recall, session_id, lineage, title_query), "_lineage_root": lineage}


def _title_entry(recall: Recall, session_id: str, lineage: str, title_query: str) -> dict[str, Any]:
    meta = recall.db.meta(session_id) or recall.db.meta(lineage)
    messages = recall.db.transcript(session_id)
    anchor = messages[0].id if messages else None
    view = recall.db.anchored(session_id, anchor) if anchor is not None else None
    title = recall.shape.strict((meta and meta.title) or title_query)

    def shaped(found: Any, fallback: Any, mark: int | None = None, cap: int = 1200) -> list[dict[str, Any]]:
        return [recall.shape.message(m, anchor=mark, cap=cap, derived=True) for m in (found or fallback)]

    return entry(lineage, {
        "session_id": session_id, "when": recall.shape.when(meta.started_at if meta else None),
        "source": meta.source if meta else "unknown", "model": (meta and meta.model) or "unknown", "title": title,
        "matched_role": "session_title", "match_message_id": anchor, "snippet": f"Session title matched: {title}",
        "bookend_start": shaped(view and view.start, messages[:3]),
        "messages": shaped(view and view.rows, messages[:5], anchor, 4000),
        "bookend_end": shaped(view and view.end, messages[-3:]),
        "messages_before": view.before if view else 0,
        "messages_after": view.after if view else max(len(messages) - 5, 0), "detail": "full"})


def _in_window(start: int | None, after: int | None, before: int | None) -> bool:
    if after is None and before is None:
        return True
    return start is not None and (after is None or start >= after) and (before is None or start < before)


def in_session(recall: Recall, session_id: str, search: Search, profile: Any) -> str:
    """Matching messages inside the session's compression lineage, one result each. Inside the
    asking session only rows that left its live transcript can match; they lead."""
    if recall.db.meta(session_id) is None:
        return recall.read_scoped(session_id, profile)
    scope = recall.db.lineage(session_id)
    own = recall.current if recall.current in scope else None
    try:
        hits = _in_lineage(recall, search, scope, own)
    except sqlite3.Error as error:
        return fail(f"Search failed: {error}")
    kept, live_skipped = hits[0], 0
    for hit in hits[1]:
        if len(kept) >= search.limit:
            break
        if recall.current and recall.in_live_context(recall.db.stored(hit.id), hit.session_id):
            live_skipped += 1
            continue
        kept.append(hit)
    results = [found for i, hit in enumerate(kept)
               if (found := recall.hydrate(scope[0], hit, search.full or i == 0)) is not None]
    for result in results:
        result["link"] = recall.link(result["session_id"])
    extra: dict[str, Any] = {"session_id": session_id}
    if not results:
        extra["message"] = ("Matches exist only in your active context; nothing earlier in this session matched."
                            if live_skipped else "No matching messages in this session. FTS5 ANDs all terms by "
                            "default — broaden with OR (`alpha OR beta`) or prefix-match with `deploy*`.")
    return recall.payload(search.query, search.detail, results, **extra, link_hint=_IN_SESSION_HINT)


def _in_lineage(recall: Recall, search: Search, scope: list[str], own: str | None) -> tuple[list[Hit], list[Hit]]:
    """(the asking session's left-live rows, the other sessions' rows): the live view hides a demoted
    tool result's original, so each other session's left-live rows are added to its leg."""
    own_hits = rows(recall, search, search.limit, left_live_in=own) if own else []
    others = [sid for sid in scope if sid != own]
    if not others or len(own_hits) >= search.limit:
        return own_hits, []
    found = rows(recall, search, _SCAN, session_ids=tuple(others))
    seen = {h.id for h in (*own_hits, *found)}
    for sid in others:
        archived = rows(recall, search, search.limit, left_live_in=sid)
        found += [h for h in archived if h.id not in seen]
        seen.update(h.id for h in archived)
    if search.sort is not None:
        found.sort(key=lambda h: (h.timestamp or 0.0, h.id), reverse=search.sort == "newest")
    return own_hits, found
