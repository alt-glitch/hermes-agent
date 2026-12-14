"""Bot Mode on the serving profile. Its permanent chat uses normal session streams and turns."""

import time
from typing import TYPE_CHECKING, Protocol

from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.bot_types import TeammateDeliveries, TeammateDelivery
from hermes.rpc.handlers.profiles import roster_hidden, roster_history, roster_home
from hermes.rpc.handlers.records import session_of
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store import bot_chat, queries

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


class TeammateWaits(Protocol):
    """The serving profile's open requests to its teammates; only a gateway, which delivers them, has any."""

    def deliveries(self, now: float) -> tuple[TeammateDelivery, ...]: ...


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.BOTS_GET)(get_chat)
    handlers.add(m.BOTS_ACTIVITY)(activity)
    handlers.add(m.BOTS_OPEN)(open_chat)
    handlers.add(m.BOTS_DELIVERIES)(deliveries)


def deliveries(call: Call[Services], params: m.Empty) -> TeammateDeliveries:
    waits = call.services.bots
    rows = waits.deliveries(time.time()) if waits is not None else ()
    return TeammateDeliveries(sender=call.services.home.profile.name, deliveries=rows)


def activity(call: Call[Services], params: m.RosterRead) -> queries.BotActivity:
    home = roster_home(call, params.profile)
    if roster_hidden(home.path):
        return queries.BotActivity()
    with roster_history(call, home) as db:
        return db.read(queries.bot_activity) if db else queries.BotActivity()


def get_chat(call: Call[Services], params: m.Empty) -> m.BotChat:
    services = call.services
    key = bot_chat.find(services.state)
    row = services.catalog.get(key) if key else None
    return m.BotChat(session=session_of(row) if row else None)


def open_chat(call: Call[Services], params: m.Empty) -> m.BotChat:
    services = call.services
    chat = bot_chat.ensure(services.state, source="desktop")
    row = services.catalog.get(chat.root)
    if row is None or row.archived:
        raise Fail("conflict", "This chat was removed or archived while opening it. Open the agent again.")
    session = session_of(row)
    services.streams.emit(None, ev.SessionsChanged(session=session.id, change="created" if chat.created else "updated"))
    return m.BotChat(session=session, created=chat.created)
