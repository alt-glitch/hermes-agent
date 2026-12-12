"""Discover local histories, preview them without writing, then open the profile's own copy."""

import os
import re
import socket
from dataclasses import replace
from typing import TYPE_CHECKING

from hermes.agent.conversation.foreign import LABELS, Conversation, ForeignSource, Log, discover
from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.foreign import ForeignImport, ForeignPage, ForeignPreview, ForeignRef, ForeignSession, ListForeign
from hermes.rpc.handlers.records import session_ref
from hermes.rpc.server import Call, Fail, Handlers
from hermes.rpc.types import Cursor
from hermes.store.foreign import find_import, import_history

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

PREVIEW_MESSAGES = 40
PREVIEW_CHARS = 8000


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.FOREIGN_LIST)(list_logs)
    handlers.add(m.FOREIGN_PREVIEW)(preview)
    handlers.add(m.FOREIGN_IMPORT)(adopt)


def _logs(source: ForeignSource | None) -> list[Log]:
    try:
        return discover(source, os.environ)
    except (OSError, RuntimeError):
        raise Fail("not_found", "Could not read the session folders on this computer.") from None


def list_logs(call: Call[Services], params: ListForeign) -> ForeignPage:
    if not 1 <= params.limit <= 50:
        raise Fail("invalid_params", "Choose a page size between 1 and 50.", path="$.limit")
    logs = _logs(params.source)
    scope = params.source or "all"
    if params.after is not None:
        match = re.fullmatch(r"(\w+):(-?\d{1,22}):([a-f0-9]{64})", params.after)
        if not match or match[1] != scope:
            raise Fail("invalid_params", "Invalid page cursor.", path="$.after")
        position = int(match[2]), match[3]
        logs = [log for log in logs if log.position < position]
    # Page before opening any logs. Even a page of entirely unreadable files advances.
    sessions: list[ForeignSession] = []
    page = logs[:params.limit]
    for log in page:
        try:
            chat = log.read()
        except (OSError, ValueError):
            continue
        sessions.append(ForeignSession(log.handle, log.source, LABELS[log.source], chat.title,
                                       chat.cwd, log.info.st_mtime, len(chat.turns), chat.turns[0].content[:200]))
    after = None
    if len(logs) > len(page):
        mtime, handle = page[-1].position
        after = Cursor(f"{scope}:{mtime}:{handle}")
    return ForeignPage(tuple(sessions), after, socket.gethostname(), len(page) - len(sessions))


def _resolve(ref: ForeignRef) -> Conversation:
    if not re.fullmatch("[0-9a-f]{64}", ref.handle):
        raise Fail("invalid_params", "Expected a session handle.", path="$.handle")
    for log in _logs(None):
        if log.handle == ref.handle:
            try:
                return log.read()
            except ValueError as error:
                raise Fail("conflict", str(error)) from None
            except OSError:
                break
    raise Fail("not_found", "The conversation is no longer available. Refresh and try again.")


def preview(call: Call[Services], params: ForeignRef) -> ForeignPreview:
    chat = _resolve(params)
    existing = call.services.state.read(lambda conn: find_import(conn, chat.origin))
    tail = chat.turns[-PREVIEW_MESSAGES:]
    clipped = tuple(replace(turn, content=turn.content[:PREVIEW_CHARS]) for turn in tail)
    return ForeignPreview(clipped, len(chat.turns), clipped != chat.turns, session_ref(existing) if existing else None)


def adopt(call: Call[Services], params: ForeignRef) -> ForeignImport:
    chat = _resolve(params)
    services = call.services
    try:
        imported = import_history(services.state, messages=chat.records(), profile=services.home.profile.name,
                                  title=chat.title, cwd=chat.directory(), origin=chat.origin)
    except ValueError as error:
        raise Fail("conflict", str(error)) from None
    session = session_ref(imported.session)
    if imported.created:
        services.streams.emit(None, ev.SessionsChanged(session=session, change="created"))
    return ForeignImport(session, not imported.created)
