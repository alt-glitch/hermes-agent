"""Run a group's local seats through their own profile registries.

A post and the queue entry that wakes the driver are one write. A member's stable
request id joins the two databases. After a restart, consult that member's receipt
before starting a turn. Publication and advancing the room are again one write.
"""

import asyncio
import hashlib
import logging
from contextlib import suppress
from typing import TYPE_CHECKING

from hermes.core import ids
from hermes.core.home import bind
from hermes.rpc.methods import NewSession, Send
from hermes.rpc.types import RequestId, SessionId
from hermes.store.admissions import Status
from hermes.store.rooms import Discussion, Refused, RoomBook, RoomId, compact

if TYPE_CHECKING:
    from hermes.gateway.bots.rooms import LocalGroups
    from hermes.rpc.host import App

log = logging.getLogger("hermes.gateway.groups")


def _session(host: LocalGroups, turn: Discussion) -> SessionId:
    scope = (host.home.profile.name, turn.group.room_id, turn.group.epoch, turn.member.profile)
    return ids.session_id("group-" + hashlib.sha256(compact(scope).encode()).hexdigest()[:40])


def _prompt(turn: Discussion) -> str:
    handles = ", ".join("@" + member.handle for member in turn.group.members)
    context = "\n".join(f"{event.label}: {event.text}" for event in turn.context if event.seq != turn.post.seq)[-16000:]
    return (f"You are @{turn.member.handle} in a group chat with {handles}. "
            "Address the user's message as yourself. You may reply PASS if you have nothing to add.\n"
            f"Shared conversation so far:\n{context}\n\n{turn.post.label}: {turn.post.text}")


def _start(app: App, session: SessionId, turn: Discussion, cwd: str) -> None:
    services = app.services
    if services.live.ledger.find(session, turn.request) is not None:
        return
    with bind(services.home):
        services.live.send(Send(session=session, request=RequestId(turn.request), text=_prompt(turn), mode="queue",
                                create=NewSession(source="group_chat", cwd=cwd), notice=True),
                           lambda key: services.catalog.get(key) is not None)


def _reply(app: App, session: SessionId, request: str) -> tuple[str, str]:
    services = app.services
    receipt = services.live.ledger.find(session, request)
    if receipt is None or receipt.status != Status.TERMINAL:
        return "", "The agent stopped before its answer could be confirmed."
    if receipt.outcome != "answered":
        return "", "The agent did not complete its turn."
    messages, _ = services.catalog.messages(session, before=None, limit=8)
    for item in reversed(messages):
        if item.role == "user":
            break
        if item.role == "assistant" and item.content and not item.tool_calls:
            return item.content, ""
    return "", ""


async def _discuss(host: LocalGroups, book: RoomBook, room: RoomId, cwd: str) -> None:
    while turn := await asyncio.to_thread(book.next_turn, room):
        app = host.peers(turn.member.profile)
        if app is None:
            # During startup the named profiles can join a little later than the host.
            return
        session = _session(host, turn)
        try:
            await asyncio.to_thread(_start, app, session, turn, cwd)
            while (running := app.services.live.running(session)) is not None:
                if turn.post.event_id not in await asyncio.to_thread(book.pending, room):
                    app.services.live.interrupt(session, running)
                    return
                await asyncio.sleep(0.15)
            text, error = await asyncio.to_thread(_reply, app, session, turn.request)
        except Exception:
            log.exception("Group turn %s could not run", turn.request)
            text, error = "", "The agent could not start a turn."
        await asyncio.to_thread(book.finish, turn, text=text, error=error)


async def _guarded(host: LocalGroups, book: RoomBook, room: RoomId, cwd: str) -> None:
    try:
        await _discuss(host, book, room, cwd)
    except Refused as error:
        log.warning("Group unavailable: %s", error)
    except Exception:
        log.exception("Group worker failed")


async def drive(host: LocalGroups, cwd: str) -> None:
    """At most one consumer per room. The gateway's task group owns shutdown."""
    workers: dict[RoomId, asyncio.Task[None]] = {}
    async with asyncio.TaskGroup() as tasks:
        while True:
            host.wake.clear()
            workers = {room: task for room, task in workers.items() if not task.done()}
            book = await asyncio.to_thread(host.book)
            if book is not None:
                for room in await asyncio.to_thread(book.active):
                    if room not in workers:
                        workers[room] = tasks.create_task(_guarded(host, book, room, cwd))
            # Also pick up cron posts and peers that started later.
            with suppress(TimeoutError):
                await asyncio.wait_for(host.wake.wait(), timeout=3)
