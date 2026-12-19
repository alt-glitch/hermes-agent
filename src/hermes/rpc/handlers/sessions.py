"""Stored sessions: list, search, read, rename, pin, archive, delete, branch, export.

All on `hermes.store.catalog.Catalog`, which answers for a conversation by its lineage root, so a
session id a client holds stays valid when compression continues it in a new row.
"""

import hashlib
import json
import re
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, assert_never

from hermes.core.config import retention as preferences
from hermes.core.config.store import Unreadable
from hermes.core.ids import InvalidId, message_uid, stored_session_id
from hermes.core.metrics import Metric, ModelFriction, ModelSwitch
from hermes.core.profiles.ownership import RunsElsewhere, require_local
from hermes.core.scalars import parse_bool
from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, effort, folders, settings
from hermes.rpc.handlers.profiles import roster_history, roster_home
from hermes.rpc.handlers.projects import directory, require_project
from hermes.rpc.handlers.records import message_of, message_ref, session_of, session_ref, transcript_message
from hermes.rpc.live.sessions import Busy, BusyElsewhere
from hermes.rpc.maintenance import busy_checker
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.transport.codec import encode
from hermes.rpc.types import (
    AttachmentPart,
    ConversationHit,
    Message,
    MessageId,
    MessageMatch,
    ModelChoice,
    SearchHit,
    SearchMatch,
    SearchRole,
    Session,
    SessionId,
    TextPart,
)
from hermes.store import prune_advisor, retention, tool_preview
from hermes.store.queries import (
    Archived,
    BadCursor,
    Filter,
    IdentifierMatch,
    Match,
    SessionQuery,
    Sources,
    Span,
    Title,
    TitleMatch,
    pinned_first,
)
from hermes.store.queries import MessageMatch as StoredMessageMatch
from hermes.store.queries import find as find_messages
from hermes.store.queries import query as run
from hermes.store.sessions import DeleteRefused, SessionStore, TitleRefused, Unsupported, clean_title

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Callable

    from hermes.agent import CompactionReport, ContextBreakdown
    from hermes.rpc.assembly import Services
    from hermes.store.catalog import Catalog, SessionRow, StoredMessage

MAX_PAGE = 500


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SESSIONS_LIST)(list_sessions)
    handlers.add(m.SESSIONS_QUERY)(query)
    handlers.add(m.SESSIONS_SEARCH)(search)
    handlers.add(m.SESSIONS_FIND)(find)
    handlers.add(m.SESSIONS_GET)(get)
    handlers.add(m.SESSION_CONTEXT_BREAKDOWN)(context_breakdown)
    handlers.add(m.SESSION_COMPRESS)(compress)
    handlers.add(m.SESSION_PRUNE)(prune)
    handlers.add(m.SESSIONS_PRUNE_ADVICE)(prune_advice)
    handlers.add(m.SESSIONS_PRUNE_DECIDE)(prune_decide)
    handlers.add(m.SESSIONS_MESSAGES)(messages)
    handlers.add(m.SESSIONS_MESSAGE)(message)
    handlers.add(m.SESSIONS_UPDATE)(update)
    handlers.add(m.SESSIONS_DELETE)(delete)
    handlers.add(m.SESSIONS_BRANCH)(branch)
    handlers.add(m.SESSIONS_EXPORT)(export)
    handlers.add(m.SESSIONS_REWIND)(rewind)


def list_sessions(call: Call[Services], params: m.ListSessions) -> m.SessionPage:
    """Deprecated for `sessions.query` (kept while the two clients still call it): every pinned conversation,
    then a page of the others, by the one session query (`queries.pinned_first`)."""
    filters: list[Filter] = [Archived(params.archived)]
    if params.sources:
        filters.append(Sources(params.sources))
    if params.title:
        filters.append(Title(params.title))
    q = SessionQuery(filters=tuple(filters), limit=_limit(params.limit), after=params.before)
    try:
        with roster_history(call, roster_home(call, params.profile)) as db:
            if db is None:
                return m.SessionPage(sessions=(), next=None)
            rows, after = db.read(lambda conn: pinned_first(conn, q))
    except BadCursor:
        raise Fail("invalid_params", "unknown cursor", path="$.before") from None
    return m.SessionPage(sessions=tuple(session_of(row) for row in rows), next=after)


def query(call: Call[Services], params: m.SessionQuery) -> m.ConversationPage:
    """`hermes.store.queries.query` on the profile's `state.db`, each row marked live when a turn runs in it."""

    started = time.perf_counter()
    try:
        home = roster_home(call, params.profile)
        with roster_history(call, home) as db:
            if db is None:
                return m.ConversationPage(rows=(), next=None, used="none", took_ms=0)
            page = db.read(lambda conn: run(conn, params))
    except BadCursor:
        raise Fail("invalid_params", "the cursor was not issued for this query", path="$.after") from None
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.limit") from None
    took = (time.perf_counter() - started) * 1000
    live = call.services.live if home.profile == call.services.home.profile else None
    rows = tuple(ConversationHit(session=session_of(row.session), match=_match(row.match),
                                 live=live is not None and (live.running(session_ref(row.session.id)) is not None
                                                            or live.running(session_ref(row.session.tip)) is not None))
                 for row in page.rows)
    return m.ConversationPage(rows=rows, next=page.next, used=page.used, took_ms=round(took, 3))


def _match(found: Match | None) -> SearchMatch | None:
    match found:
        case None:
            return None
        case TitleMatch() | IdentifierMatch():
            return found
        case StoredMessageMatch():
            return MessageMatch(snippet=found.snippet, ranges=found.ranges, role=_role(found.role), at=found.at,
                                hits=found.hits, message=None if found.message is None else message_ref(found.message))
        case _:
            assert_never(found)


def search(call: Call[Services], params: m.SearchSessions) -> m.SearchResult:
    """Deprecated for `sessions.query`: the conversations whose messages match, each with its newest matching
    message, the matches marked `>>>`/`<<<` in the snippet (what this verb always sent)."""
    if not params.query.strip() or not params.roles:
        return m.SearchResult(hits=())
    q = SessionQuery(text=params.query, roles=params.roles, limit=_limit(params.limit),
                     filters=(Archived(None), Sources((), exclude=True)))
    page = call.services.state.read(lambda conn: run(conn, q))
    return m.SearchResult(hits=tuple(
        SearchHit(session=session_of(row.session), message=message_ref(found.message), role=_role(found.role),
                  snippet=_marked(found.snippet, found.ranges), at=found.at)
        for row in page.rows if isinstance(found := row.match, StoredMessageMatch) and found.message is not None))


def find(call: Call[Services], params: m.FindInSession) -> m.FoundMessages:
    """A search inside one conversation, answered from the store's full-text index (older pages need not be
    loaded)."""
    _row(call.services.catalog, params.session)
    found, more = call.services.state.read(
        lambda conn: find_messages(conn, stored_session_id(params.session), params.text, params.roles,
                                   _limit(params.limit)))
    return m.FoundMessages(hits=tuple(
        m.FoundMessage(message=message_ref(hit.message), role=_role(hit.role), snippet=hit.snippet,
                       ranges=hit.ranges, at=hit.at) for hit in found), more=more)


def _marked(snippet: str, ranges: tuple[Span, ...]) -> str:
    out, at = [], 0
    for span in ranges:
        out += [snippet[at:span.start], ">>>", snippet[span.start:span.end], "<<<"]
        at = span.end
    return "".join([*out, snippet[at:]])


def get(call: Call[Services], params: m.SessionRef) -> Session:
    return session_of(_row(call.services.catalog, params.session))


def context_breakdown(call: Call[Services], params: m.SessionRef) -> m.SessionContext:
    """A passive read. Never open a session, refresh a login, or ask the provider for a window."""
    report = stored_context(call.services, params.session)
    return m.SessionContext(model=report.model, context_max=report.context_max, context_used=report.context_used,
                            estimated_total=report.estimated_total, source=report.source,
                            categories=tuple(m.ContextCost(id=c.id, tokens=c.tokens) for c in report.categories))


def stored_context(services: Services, session: SessionId) -> ContextBreakdown:
    """The stored conversation's context reading (its tip's prompt, rows and the provider's last count),
    without opening it: a cron run stays read-only and an ended conversation stays ended."""
    from hermes.agent import context_usage
    from hermes.model import context_window
    from hermes.store import SessionStore

    saved = SessionStore(services.catalog.db).load_tip(stored_session_id(session))
    if saved is None:
        raise Fail("not_found", f"no session {session}")
    try:
        route = config_files.read(services.home).merged.get("model")
    except Fail:
        route = None
    configured = None
    if (isinstance(route, dict) and route.get("default") == saved.model
            and route.get("provider") in (None, "", "auto", saved.provider)):
        configured = route.get("context_length")
    window = context_window(saved.model, saved.provider or "",
                            configured if isinstance(configured, int) else None, default=0) if saved.model else 0
    return context_usage.stored(saved, window)


def _offer(services: Services) -> prune_advisor.Offer | None:
    owner = services.profile_owner
    if owner.problem():
        return None
    current = prune_advisor.offer(owner.path, config_files.environ())
    return current if current and current.owner == owner else None


def _token(offer: prune_advisor.Offer) -> str:
    policy = (str(offer.owner.path), offer.owner.identity, offer.days)
    return hashlib.sha256(json.dumps(policy).encode()).hexdigest()


def prune_advice(call: Call[Services], params: m.Empty) -> m.PruneAdvice:
    current = _offer(call.services)
    if current is not None:
        advice = current.refresh() if current.stale else current.cached
        if advice is not None:
            return m.PruneAdvice(offer=_token(current), lines=advice.lines())
    return m.PruneAdvice()


def prune_decide(call: Call[Services], params: m.PruneDecision) -> m.Ok:
    current = _offer(call.services)
    if current is None or _token(current) != params.offer:
        raise Fail("conflict", "This low-disk reminder is no longer current.")
    try:
        if params.action == "later":
            preferences.later(current.owner, current.environ, offered_days=current.days)
        else:
            preferences.save(current.owner, current.environ, params.action == "on", offered_days=current.days)
            config_files.changed(call.services, "sessions.auto_prune")
    except ValueError as error:
        raise Fail("conflict", str(error)) from error
    except (OSError, Unreadable) as error:
        raise Fail("internal", preferences.SAVE_FAILED) from error
    return m.Ok()


def prune(call: Call[Services], params: m.PruneSessions) -> m.Pruned:
    """Re-select inside the profile owner's transaction. Never trust a client list of ids."""
    services = call.services
    policy = (retention.NeverActive(params.never_active_before) if params.never_active_before is not None
              else retention.Prune(params.include_archived, params.include_pinned))
    if isinstance(policy, retention.NeverActive) and policy.before > time.time():
        raise Fail("conflict", "The never-active cutoff must be in the past.")

    def apply(conn: sqlite3.Connection) -> retention.Removed:
        if reason := services.profile_owner.problem():
            raise DeleteRefused(reason)
        return retention.apply(conn, params.filters, policy, params.reviewed, time.time(),
                               busy=busy_checker(services.home))

    try:
        result = services.state.write(apply)
    except (DeleteRefused, RunsElsewhere) as error:
        raise Fail("conflict", str(error)) from None
    except Unsupported as error:
        raise Fail("unsupported", str(error)) from None
    retention.remove_transcripts(services.profile_owner, SessionStore(services.state), set(result.ids))
    for ident in result.ids:
        services.engine.ended(session_ref(ident), "deleted")   # plugins' session.end, as `main`'s on_session_delete
        services.devices.release(session_ref(ident))   # its route to the user's computer (`main` 295d4d1aaa)
        services.streams.emit(None, ev.SessionsChanged(session=session_ref(ident), change="deleted"))
    return m.Pruned(deleted=len(result.ids), routing_deleted=result.routes, skipped=result.skipped)


def compress(call: Call[Services], params: m.Compress) -> m.Compressed:
    """The confirmation belongs to the last visible message, even across a lineage change."""
    from hermes.rpc.assembly import newest_message

    services = call.services

    def unchanged(key: SessionId) -> None:
        if newest_message(services.catalog, key) != params.through:
            raise Fail("conflict", "The conversation has changed. Review it before compacting.")

    report = compact_now(services, params.session, check=unchanged)
    return m.Compressed(outcome=report.outcome, tokens_before=report.tokens_before, tokens_after=report.tokens_after,
                        rows_before=report.rows_before, rows_after=report.rows_after)


def compact_now(services: Services, session: SessionId, focus: str | None = None, *,
                check: Callable[[SessionId], None] | None = None, keep: int | None = None) -> CompactionReport:
    """`sessions.compress`'s change for any caller holding this server's services (`/compress`): under the
    conversation's compaction claim, *check* first, then summarize. Raises `Fail` with the words to show."""
    from hermes.agent import SessionBusy
    from hermes.model import Cancelled

    key = session_ref(_row(services.catalog, session).id)
    try:
        with services.live.compacting(key) as cancel:
            require_local(services.home)
            row = _row(services.catalog, key)
            if row.source == "cron":
                raise Fail("conflict", "This scheduled run is read-only.")
            if check is not None:
                check(key)
            config = config_files.read(services.home).merged.get("compression")
            if isinstance(config, dict) and parse_bool(config.get("checkpoint_required"), False):
                raise Fail("unsupported", "Compression requires a completed memory checkpoint.")
            report = services.engine.compact(key, cancel, focus, keep)
            if report.outcome in ("compacted", "fallback"):
                services.live.updated(key)
            return report
    except (Busy, BusyElsewhere, SessionBusy) as busy:
        raise Fail("busy", str(busy)) from None
    except RunsElsewhere:
        raise Fail("conflict", "This profile runs elsewhere.") from None
    except Cancelled:
        raise Fail("conflict", "Compression was interrupted.") from None


def messages(call: Call[Services], params: m.ReadMessages) -> m.MessagePage:
    preview = params.tool_preview_chars
    if preview is not None and not 1 <= preview <= tool_preview.MAX_PREVIEW:
        raise Fail("invalid_params", f"tool_preview_chars must be an integer between 1 and {tool_preview.MAX_PREVIEW}",
                   path="$.tool_preview_chars")
    return message_page(call.services.catalog, params, preview)


def message(call: Call[Services], params: m.ReadMessage) -> Message:
    catalog = call.services.catalog
    _row(catalog, params.session)
    try:
        row = catalog.shown_message(params.session, message_uid(params.message))
    except InvalidId:
        row = None
    if row is None:
        raise Fail("not_found", f"no message {params.message} in {params.session}", path="$.message")
    return transcript_message(row)


def message_page(catalog: Catalog, params: m.TranscriptPage, preview: int | None = None) -> m.MessagePage:
    """A page of the stored transcript; with *preview*, long tool outputs cut (`tool_preview`)."""
    _row(catalog, params.session)
    try:
        rows, more = catalog.messages(params.session, before=params.before, limit=_limit(params.limit),
                                      preview=preview)
    except KeyError:
        raise Fail("not_found", f"no message {params.before} in {params.session}", path="$.before") from None
    return m.MessagePage(messages=tuple(transcript_message(row) for row in rows), more=more)


def update(call: Call[Services], params: m.UpdateSession) -> Session:
    from hermes.store.catalog import UNSET, BotChatProtected, EffortConflict, ProjectChanged, ProjectMove, TitleTaken

    # stored as `main` stores a title: control and invisible characters dropped, whitespace runs collapsed
    try:
        title = UNSET if params.title is None else clean_title(params.title)
    except TitleRefused as error:
        raise Fail("invalid_params", str(error), path="$.title") from None
    services = call.services

    if params.seen_through is not None and params.unread is not False:
        raise Fail("invalid_params", "A read receipt requires unread=false.", path="$.seen_through")
    project = params.project.target if isinstance(params.project, ProjectMove) else params.project
    if project:
        require_project(services.home.path, project)
    pin = effort.change(_row(services.catalog, params.session), params) if params.reasoning is not None else None
    switched = _switch(call, params.session, params.model) if params.model is not None else None
    left = _row(services.catalog, params.session).model if switched is not None else None

    def write() -> Session:
        row = call.services.catalog.update(
            params.session, title=title, pinned=params.pinned, archived=params.archived, cwd=params.cwd,
            unread=params.unread, project=params.project, seen_through=params.seen_through,
            model=params.model.model if params.model else None,
            provider=params.model.provider if params.model else None, effort=pin)
        session = session_of(row)
        if switched is not None:
            for metric in switched:
                services.metrics.record(metric)
            if left and params.model is not None:   # the model is told at its next message (`main`'s switch note)
                services.engine.model_switched(row.id, left, params.model.model, params.model.provider)
        services.streams.emit(session.id, ev.SessionUpdated(session=session))
        services.streams.emit(None, ev.SessionsChanged(session=session.id, change="updated"))
        return session

    try:
        if params.cwd is None:
            if params.cwd_source is not None:
                raise Fail("invalid_params", "A folder selection requires cwd.", path="$.cwd")
            return write()
        if params.cwd_source is None:
            directory(params.cwd)
        key = session_ref(_row(services.catalog, params.session).id)

        def move() -> tuple[Session, None]:
            if (any(not proc.finished for proc in services.engine.processes(key))
                    or any(not tree.settled for tree in services.engine.delegations(key))):
                raise Fail("busy", "Wait for background work to finish before changing folders.")
            if params.cwd_source is not None:
                folders.verify_selection(services, m.BrowseFolders(
                    session=params.session, path=params.cwd, source=params.cwd_source))
            return write(), None

        return services.live.exclusive(key, move)
    except (Busy, BusyElsewhere) as busy:
        raise Fail("busy", f"{busy}. Change folders when the turn ends.") from None
    except KeyError:
        raise Fail("not_found", f"no session {params.session}") from None
    except BotChatProtected as error:
        raise Fail("conflict", str(error), path="$.title") from None
    except ProjectChanged as error:
        raise Fail("conflict", str(error), path="$.project") from None
    except EffortConflict as error:
        raise Fail("conflict", str(error), path="$.reasoning") from None
    except TitleTaken as taken:
        raise Fail("conflict", str(taken), path="$.title") from None


def delete(call: Call[Services], params: m.SessionRef) -> m.Deleted:
    services = call.services
    row = services.catalog.get(params.session)
    if row is None:
        return m.Deleted(deleted=False)
    key = session_ref(row.id)
    # A second window can be served by a different process. Keep the same admission gate
    # as rewind and branch across the write, even when this process has never seen a turn.
    try:
        deleted = services.live.exclusive(key, lambda: (services.catalog.delete(key), None))
    except DeleteRefused as error:
        raise Fail("conflict", str(error)) from error
    except (Busy, BusyElsewhere) as busy:
        raise Fail("busy", f"{busy}. Stop the turn before deleting this conversation.") from None
    if deleted:
        services.engine.ended(key, "deleted")   # plugins' session.end, as `main`'s on_session_delete
        services.devices.release(key)   # its route to the user's computer (`main` 295d4d1aaa)
        services.streams.emit(None, ev.SessionsChanged(session=key, change="deleted"))
    return m.Deleted(deleted=deleted)


def branch(call: Call[Services], params: m.BranchSession) -> Session:
    from hermes.store.catalog import SessionExists, TitleTaken

    catalog = call.services.catalog
    source = _row(catalog, params.session)
    if source.source == "cron" and not source.ended:
        raise Fail("busy", "Wait for the scheduled run to finish before branching.")
    key = session_ref(source.id)

    def copy() -> tuple[SessionRow, None]:
        return catalog.branch(key, new_id=params.new_session, through=params.through, title=params.title,
                              now=time.time()), None

    try:
        row = call.services.live.exclusive(key, copy)
    except (Busy, BusyElsewhere) as busy:
        raise Fail("busy", f"{busy}. Branch when the turn ends.") from None
    except TitleTaken:
        raise Fail("conflict", f"another session is titled {params.title!r}", path="$.title") from None
    except KeyError:
        raise Fail("not_found", f"no message {params.through} in {params.session}", path="$.through") from None
    except SessionExists:
        raise Fail("conflict", f"session {params.new_session} already exists", path="$.new_session") from None
    call.services.streams.emit(None, ev.SessionsChanged(session=session_ref(row.id), change="created"))
    return session_of(row)


def rewind(call: Call[Services], params: m.Rewind) -> m.Rewound:
    """Undo, retry, edit: the user message `through` and everything after it leave the conversation.
    The removed ids are the shown messages from `through` on that are gone afterwards, so a client
    drops exactly those (a failed turn's notice after them included)."""
    return rewind_through(call.services, params.session, params.through)


def rewind_through(services: Services, session: SessionId, through: MessageId) -> m.Rewound:
    """`sessions.rewind`'s change, for any caller holding this server's services (`/undo`, `/retry`)."""
    from hermes.agent import SessionBusy
    from hermes.rpc.assembly import newest_message

    params = m.Rewind(session=session, through=through)
    row = _row(services.catalog, params.session)
    if row.source == "cron":
        raise Fail("conflict", "This scheduled run is read-only.")
    key = session_ref(row.id)

    def change() -> tuple[m.Rewound, ev.Event | None]:
        before = _tail(services.catalog, key, params.through)
        if not before:  # gone already: a repeat removes nothing
            return m.Rewound(removed=(), text="", last_message=newest_message(services.catalog, key)), None
        prompt = services.catalog.visible_message(key, params.through)
        if prompt is not None and prompt.role == "user":
            if not services.catalog.active_message(row.tip, params.through):
                raise Fail("conflict", "That message was summarized when the chat was compressed, "
                           "so it can't be restored or edited anymore.", path="$.through")
            # Do not remove history only to discover on resend that the original file is gone.
            for part in message_of(prompt).parts:
                if isinstance(part, AttachmentPart):
                    try:
                        present = services.attachments.file(part.attachment).is_file()
                    except (Fail, OSError):
                        present = False
                    if not present:
                        raise Fail("not_found", f"{part.name} is no longer available. "
                                   "The original conversation is unchanged.", path="$.through")
        text = services.engine.rewind(key, params.through)
        if text is None:
            raise Fail("invalid_params", f"{params.through} is not a user message of {params.session}",
                       path="$.through")
        kept = set(_tail(services.catalog, key, before[0]))
        removed = tuple(uid for uid in before if uid not in kept)
        last = newest_message(services.catalog, key)
        return m.Rewound(removed=removed, text=text, last_message=last), ev.HistoryRewound(removed=removed,
                                                                                          last_message=last)

    try:
        return services.live.exclusive(key, change)
    except (Busy, BusyElsewhere, SessionBusy) as busy:
        raise Fail("busy", f"{busy}; take it back when the turn ends") from None


def _tail(catalog: Catalog, key: SessionId, through: MessageId) -> list[MessageId]:
    """The shown messages from *through* to the newest, oldest first ([] when *through* is not shown)."""
    found: list[MessageId] = []
    before: str | None = None
    while True:
        rows, more = catalog.messages(key, before=before, limit=MAX_PAGE)
        found[:0] = [message_ref(row.uid) for row in rows]
        if through in found:
            return found[found.index(through):]
        if not more or not rows:
            return []
        before = rows[0].uid


def export(call: Call[Services], params: m.ExportSession) -> m.Export:
    catalog = call.services.catalog
    session = session_of(_row(catalog, params.session))
    every = _all_messages(catalog, params.session)
    stem = f"{_part(session.title or '')}-{_part(session.id)[:8]}"
    if params.format == "json":
        document = {
            "exported_at": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "session_id": session.id, "title": session.title, "session": encode(session),
            "message_count": len(every), "messages": [_json_message(row) for row in every],
        }
        return m.Export(filename=f"{stem}.json", mime="application/json",
                        content=json.dumps(document, ensure_ascii=False, indent=2))
    return m.Export(filename=f"{stem}.md", mime="text/markdown",
                    content=_markdown(session, tuple(message_of(row) for row in every)))


def _part(text: str) -> str:
    """Desktop's portable download names, including when a title or id contains a path."""
    return re.sub("[^a-z0-9._-]+", "-", text.strip().lower()).strip("-")[:48] or "session"


def _json_message(row: StoredMessage) -> dict[str, object]:
    """Keep wire parts and the original Desktop export fields, without private replay data."""
    message = message_of(row)
    content = row.content
    if message.role == "user" and any(isinstance(p, AttachmentPart) for p in message.parts):
        content = "\n".join(p.text for p in message.parts if isinstance(p, TextPart))
    return {
        "id": message.id, "role": message.role, "parts": encode(message.parts), "created_at": message.created_at,
        "timestamp": row.timestamp, "display_kind": row.display_kind, "content": content,
        "reasoning": row.reasoning, "tool_calls": row.tool_calls, "tool_name": row.tool_name,
        "tool_call_id": row.tool_call_id, "finish_reason": row.finish_reason,
    }


def _all_messages(catalog: Catalog, session: SessionId) -> tuple[StoredMessage, ...]:
    pages: list[list[StoredMessage]] = []
    before: str | None = None
    while True:
        rows, more = catalog.messages(session, before=before, limit=MAX_PAGE)
        pages.append(rows)
        if not more or not rows:
            break
        before = rows[0].uid
    return tuple(message for page in reversed(pages) for message in page)


def _markdown(session: Session, messages: tuple[Message, ...]) -> str:
    lines = [f"# {session.title or session.preview or session.id}", ""]
    for message in messages:
        for part in message.parts:
            match part.kind:
                case "text" if message.role in ("user", "assistant"):
                    lines += [f"**{message.role.title()}:** {getattr(part, 'text', '')}", ""]
                case "tool_call":
                    lines += [f"> tool `{getattr(part, 'name', '')}` {getattr(part, 'arguments', '')}", ""]
                case "tool_result":
                    lines += ["```", getattr(part, "content", ""), "```", ""]
                case _:
                    pass
    return "\n".join(lines)


def _switch(call: Call[Services], session: SessionId, choice: ModelChoice) -> tuple[Metric, ...] | None:
    """A conversation moved to another model (a typed `/model`, a picker): `main`'s `record_model_switch`
    rows, `hermes.model_switch.count` and the `switch_away` friction against the model it left. None when
    the choice is the one it already runs."""
    from hermes.agent.metering import Attribution, chosen_names  # deferred like every hermes.agent import here

    row = _row(call.services.catalog, session)
    current = (row.provider, row.model) if row.provider and row.model else None
    if current is None and (default := settings.models_list(call, m.Empty()).current) is not None:
        current = (default.provider, default.model)
    if current is None or current == (choice.provider, choice.model):
        return None
    left = chosen_names(*current)
    chosen = chosen_names(choice.provider, choice.model)
    return (ModelSwitch(Attribution.of(row.source).surface, left[0], chosen[0]),
            ModelFriction(left[1], left[0], "switch_away"))


def _row(catalog: Catalog, session: SessionId) -> SessionRow:
    row = catalog.get(session)
    if row is None:
        raise Fail("not_found", f"no session {session}")
    return row


def _limit(limit: int) -> int:
    return max(1, min(limit, MAX_PAGE))


def _role(role: str) -> SearchRole:
    return "tool" if role == "tool" else "assistant" if role == "assistant" else "user"
