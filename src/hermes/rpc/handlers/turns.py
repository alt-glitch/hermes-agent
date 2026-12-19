"""Turns: send (start, queue, steer, or interrupt and run next), interrupt, unqueue, answer a prompt.

All through `_live.Live`, the registry that holds each session's busy token and inbox.
"""

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from hermes.model import RouteError
from hermes.rpc import methods as m
from hermes.rpc.handlers import effort
from hermes.rpc.handlers.projects import directory, require_project
from hermes.rpc.live.sessions import Busy, BusyElsewhere, DecisionNotOffered, OnHold
from hermes.rpc.presence import kind_of
from hermes.rpc.server import Call, Fail, Handlers, ParamPath
from hermes.rpc.types import SessionId, SessionInfo
from hermes.store import inbox

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

# What a client may mint as a new session id: the server's own ids (`20261210_143000_ab12cd`) fit.
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.SESSION_INFO)(info)
    handlers.add(m.TURN_SEND)(send)
    handlers.add(m.TURN_INTERRUPT)(interrupt)
    handlers.add(m.TURN_UNQUEUE)(unqueue)
    handlers.add(m.TURN_RESUME)(resume)
    handlers.add(m.TURN_RESPOND)(respond)
    handlers.add(m.TURN_LOCK_ANSWER)(lock_answer)


def send(call: Call[Services], params: m.Send, *, skill_revision: str = "", skill_replay: str | None = None
         ) -> m.Receipt:
    """Admit *params* as a turn. A server-side resend of a skill turn (`/retry`) passes the revision it was
    checked against and the text it was first sent with (*skill_replay*), never taken from a client."""
    from hermes.store.admissions import Reused

    services = call.services
    if params.create is not None and not SESSION_ID.fullmatch(params.session):
        raise Fail("invalid_params", "a new session id is 1-128 letters, digits and _ . : -", path="$.session")
    row = services.catalog.get(params.session)
    if params.create and row is None:
        effort.validate_create(services.home, params.create)
    if params.context_paths and (not call.connection.authenticated_socket or call.connection.client != "desktop"
                                 or params.notice or params.widget or params.mode == "steer"
                                 or params.instructions or params.guidance or len(params.context_paths) > 16):
        raise Fail("invalid_params", "file context requires an explicit user turn and at most 16 paths",
                   path="$.context_paths")
    if widget := params.widget:
        from hermes.rpc.artifacts import widget_source
        from hermes.rpc.handlers.records import message_of

        if (params.mode != "queue" or params.create or params.notice or params.skill or params.instructions
                or params.guidance or params.attachments or len(params.text) > 500):
            raise Fail("invalid_params", "a widget can send only a plain prompt of at most 500 characters",
                       path="$.widget")
        source = services.catalog.visible_message(params.session, widget.message)
        if not source or not widget_source(message_of(source), widget.identity):
            raise Fail("invalid_params", "widget missing from this chat's visible history", path="$.widget")
    if params.create and params.create.source == "desktop" and params.create.cwd is not None and row is None:
        directory(params.create.cwd, path=ParamPath("$.create.cwd"))
    if params.create and params.create.project is not None and row is None:
        require_project(services.home.path, params.create.project, path=ParamPath("$.create.project"))
    if params.skill and (params.notice or params.mode == "steer" or not params.text.lstrip().startswith("/")):
        raise Fail("invalid_params", "a skill needs a /command in its own user turn", path="$.skill")
    if params.mode == "steer" and params.instructions:
        raise Fail("invalid_params", "a steer cannot change a running turn's instructions", path="$.instructions")
    if params.mode == "steer" and params.guidance:
        raise Fail("invalid_params", "a steer carries no guidance of its own", path="$.guidance")
    if not params.text.strip() and not params.attachments:
        raise Fail("invalid_params", "nothing to send", path="$.text")
    if row is not None:
        if row.source == "cron":
            # A terminal's launch options cannot turn an automated transcript
            # into a Desktop chat. Use the authenticated connection's surface.
            renderer = call.connection.authenticated_socket and call.connection.client in ("desktop", "web")
            status = inbox.state(services.state, row.tip)
            if status is not inbox.State.CONTINUED and not (renderer and status is inbox.State.FINISHED):
                raise Fail("conflict", "This scheduled run is read-only.")
        if params.session != row.id:
            params = replace(params, session=SessionId(row.id))

    def resolve_skill() -> str:
        from hermes.core.config.store import Unreadable
        from hermes.core.profiles.ownership import RunsElsewhere

        try:
            revision = services.engine.queued_skill(params.session, params.text)
        except (ValueError, OSError, RunsElsewhere, Unreadable):
            raise Fail("invalid_params", "The skill is unavailable. Check enabled skills and resend.",
                       path="$.skill") from None
        if revision is None:
            raise Busy(params.session)
        return revision

    if row is not None or params.create is not None:   # never for a deleted conversation (its route is released)
        services.devices.note(params.session, call.connection)  # a device-declaring Desktop: this chat's computer
    try:
        # A person's prompt waits while `hermes pause` holds new work, as `main` holds every interactive
        # turn (GW-1, #134889); a completion notice is not new work.
        return services.live.send(params, lambda session: services.catalog.get(session) is not None,
                                  desktop=call.connection.desktop,
                                  client="" if params.notice else kind_of(call.connection.client),
                                  skill_revision=skill_revision,
                                  skill_replay=skill_replay, resolve_skill=resolve_skill,
                                  pausable=not params.notice)
    except OnHold as held:
        raise Fail("conflict", held.notice, paused=True) from None
    except KeyError:
        raise Fail("not_found", f"no session {params.session}; pass `create` to start one") from None
    except (Busy, BusyElsewhere) as busy:
        raise Fail("busy", f"{busy}; send again when it finishes") from None
    except Reused:
        raise Fail("conflict", "this request id was already used for different content", path="$.request") from None


def info(call: Call[Services], params: m.InfoParams) -> SessionInfo:
    from hermes.agent import SessionNotFound

    services = call.services
    key = _conversation(call, params.session)
    if services.catalog.get(key) is None:
        if params.create is None:
            raise Fail("not_found", f"no session {params.session}; pass `create` to describe a new one")
        if not SESSION_ID.fullmatch(params.session):
            raise Fail("invalid_params", "a new session id is 1-128 letters, digits and _ . : -", path="$.session")
        effort.validate_create(services.home, params.create)
    try:
        return services.engine.info(key, params.create)
    except SessionNotFound:
        raise Fail("not_found", f"no session {params.session}") from None
    except RouteError as error:
        raise Fail("conflict", error.guidance()) from None


def interrupt(call: Call[Services], params: m.Interrupt) -> m.Interrupted:
    return m.Interrupted(turn=call.services.live.interrupt(_conversation(call, params.session), params.turn,
                                                           hold=params.hold))


def resume(call: Call[Services], params: m.Resume) -> m.Resumed:
    return m.Resumed(turn=call.services.live.resume(_conversation(call, params.session)))


def unqueue(call: Call[Services], params: m.Unqueue) -> m.Unqueued:
    return m.Unqueued(removed=call.services.live.unqueue(_conversation(call, params.session), params.request))


def respond(call: Call[Services], params: m.Respond) -> m.Responded:
    try:
        accepted, closed = call.services.live.answer(_conversation(call, params.session), params.prompt,
                                                     params.answer, params.request)
    except DecisionNotOffered as error:
        raise Fail("invalid_params", str(error), path="$.answer.decision") from None
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.answer.kind") from None
    return m.Responded(accepted=accepted, closed=closed.outcome if closed is not None else None,
                       reason=closed.reason if closed is not None else None)


def lock_answer(call: Call[Services], params: m.LockAnswer) -> m.Locked:
    try:
        accepted, closed = call.services.live.lock_answer(_conversation(call, params.session), params.prompt,
                                                          params.question, params.answer)
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.question") from None
    return m.Locked(accepted=accepted, closed=closed)


def _conversation(call: Call[Services], session: SessionId) -> SessionId:
    """A client may hold any id of a conversation; the registry keys by its root."""
    row = call.services.catalog.get(session)
    return SessionId(row.id) if row is not None else session
