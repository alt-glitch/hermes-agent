"""Stored sessions: list, search, read, rename, pin, archive, delete, branch, export.

All on `hermes.store.catalog.Catalog`, which answers for a conversation by its lineage root, so a
session id a client holds stays valid when compression continues it in a new row.
"""

import json
import time
from typing import TYPE_CHECKING, assert_never

from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.handlers.records import message_of, message_ref, session_of, session_ref
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.transport.codec import encode
from hermes.rpc.types import (
    ConversationHit,
    Cursor,
    Message,
    MessageId,
    MessageMatch,
    SearchHit,
    SearchMatch,
    SearchRole,
    Session,
    SessionId,
    TitleMatch,
)
from hermes.store.queries import Match, SessionQuery
from hermes.store.queries import MessageMatch as StoredMessageMatch
from hermes.store.queries import TitleMatch as StoredTitleMatch

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.store.catalog import Catalog, SessionRow

MAX_PAGE = 500


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SESSIONS_LIST)(list_sessions)
    handlers.add(m.SESSIONS_QUERY)(query)
    handlers.add(m.SESSIONS_SEARCH)(search)
    handlers.add(m.SESSIONS_GET)(get)
    handlers.add(m.SESSIONS_MESSAGES)(messages)
    handlers.add(m.SESSIONS_UPDATE)(update)
    handlers.add(m.SESSIONS_DELETE)(delete)
    handlers.add(m.SESSIONS_BRANCH)(branch)
    handlers.add(m.SESSIONS_EXPORT)(export)
    handlers.add(m.SESSIONS_REWIND)(rewind)


def list_sessions(call: Call[Services], params: m.ListSessions) -> m.SessionPage:
    from hermes.store.catalog import PageKey

    try:
        after = PageKey.parse(params.before) if params.before else None
    except ValueError:
        raise Fail("invalid_params", "unknown cursor", path="$.before") from None
    rows, key = call.services.catalog.page(limit=_limit(params.limit), after=after, archived=params.archived,
                                           sources=params.sources, title=params.title)
    return m.SessionPage(sessions=tuple(session_of(row) for row in rows),
                         next=Cursor(key.to_text()) if key is not None else None)


def query(call: Call[Services], params: SessionQuery) -> m.ConversationPage:
    """`hermes.store.queries.query` on the profile's `state.db`, each row marked live when a turn runs in it."""
    from hermes.store.queries import BadCursor
    from hermes.store.queries import query as run

    started = time.perf_counter()
    try:
        page = call.services.state.read(lambda conn: run(conn, params))
    except BadCursor:
        raise Fail("invalid_params", "the cursor was not issued for this query", path="$.after") from None
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.limit") from None
    took = (time.perf_counter() - started) * 1000
    live = call.services.live
    rows = tuple(ConversationHit(session=session_of(row.session), match=_match(row.match),
                                 live=live.running(session_ref(row.session.id)) is not None
                                 or live.running(session_ref(row.session.tip)) is not None)
                 for row in page.rows)
    return m.ConversationPage(rows=rows, next=page.next, used=page.used, took_ms=round(took, 3))


def _match(found: Match | None) -> SearchMatch | None:
    match found:
        case None:
            return None
        case StoredTitleMatch(snippet=snippet, ranges=ranges):
            return TitleMatch(snippet=snippet, ranges=ranges)
        case StoredMessageMatch():
            return MessageMatch(snippet=found.snippet, ranges=found.ranges, role=_role(found.role), at=found.at,
                                hits=found.hits, message=None if found.message is None else message_ref(found.message))
        case _:
            assert_never(found)


def search(call: Call[Services], params: m.SearchSessions) -> m.SearchResult:
    if not params.query.strip():
        return m.SearchResult(hits=())
    hits = call.services.catalog.search(params.query, limit=_limit(params.limit), roles=params.roles)
    return m.SearchResult(hits=tuple(
        SearchHit(session=session_of(hit.session), message=message_ref(hit.uid), role=_role(hit.role),
                  snippet=hit.snippet, at=hit.timestamp) for hit in hits))


def get(call: Call[Services], params: m.SessionRef) -> Session:
    return session_of(_row(call.services.catalog, params.session))


def messages(call: Call[Services], params: m.ReadMessages) -> m.MessagePage:
    catalog = call.services.catalog
    _row(catalog, params.session)
    try:
        rows, more = catalog.messages(params.session, before=params.before, limit=_limit(params.limit))
    except KeyError:
        raise Fail("not_found", f"no message {params.before} in {params.session}", path="$.before") from None
    return m.MessagePage(messages=tuple(message_of(row) for row in rows), more=more)


def update(call: Call[Services], params: m.UpdateSession) -> Session:
    from hermes.store.catalog import UNSET, TitleTaken

    title = UNSET if params.title is None else (params.title.strip() or None)
    try:
        row = call.services.catalog.update(
            params.session, title=title, pinned=params.pinned, archived=params.archived,
            model=params.model.model if params.model else None,
            provider=params.model.provider if params.model else None)
    except KeyError:
        raise Fail("not_found", f"no session {params.session}") from None
    except TitleTaken:
        raise Fail("conflict", f"another session is titled {params.title!r}", path="$.title") from None
    session = session_of(row)
    call.services.streams.emit(session.id, ev.SessionUpdated(session=session))
    call.services.streams.emit(None, ev.SessionsChanged(session=session.id, change="updated"))
    return session


def delete(call: Call[Services], params: m.SessionRef) -> m.Deleted:
    services = call.services
    row = services.catalog.get(params.session)
    if row is None:
        return m.Deleted(deleted=False)
    if services.streams.state(session_ref(row.id)).turn is not None:
        raise Fail("busy", "a turn is running in this session; stop it first")
    deleted = services.catalog.delete(row.id)
    if deleted:
        services.streams.emit(None, ev.SessionsChanged(session=session_ref(row.id), change="deleted"))
    return m.Deleted(deleted=deleted)


def branch(call: Call[Services], params: m.BranchSession) -> Session:
    from hermes.store.catalog import SessionExists

    catalog = call.services.catalog
    _row(catalog, params.session)
    try:
        row = catalog.branch(params.session, new_id=params.new_session, through=params.through, title=params.title,
                             now=time.time())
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
    from hermes.agent import SessionBusy
    from hermes.rpc.assembly import newest_message
    from hermes.rpc.live.sessions import Busy, BusyElsewhere

    services = call.services
    key = session_ref(_row(services.catalog, params.session).id)

    def change() -> tuple[m.Rewound, ev.Event | None]:
        before = _tail(services.catalog, key, params.through)
        if not before:  # gone already: a repeat removes nothing
            return m.Rewound(removed=(), text="", last_message=newest_message(services.catalog, key)), None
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
    stem = (session.title or session.id).replace("/", "-")[:80]
    if params.format == "json":
        document = {"session": encode(session), "messages": encode(every)}
        return m.Export(filename=f"{stem}.json", mime="application/json",
                        content=json.dumps(document, ensure_ascii=False, indent=2))
    return m.Export(filename=f"{stem}.md", mime="text/markdown", content=_markdown(session, every))


def _all_messages(catalog: Catalog, session: SessionId) -> tuple[Message, ...]:
    pages: list[tuple[Message, ...]] = []
    before: str | None = None
    while True:
        rows, more = catalog.messages(session, before=before, limit=MAX_PAGE)
        pages.append(tuple(message_of(row) for row in rows))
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


def _row(catalog: Catalog, session: SessionId) -> SessionRow:
    row = catalog.get(session)
    if row is None:
        raise Fail("not_found", f"no session {session}")
    return row


def _limit(limit: int) -> int:
    return max(1, min(limit, MAX_PAGE))


def _role(role: str) -> SearchRole:
    return "tool" if role == "tool" else "assistant" if role == "assistant" else "user"
