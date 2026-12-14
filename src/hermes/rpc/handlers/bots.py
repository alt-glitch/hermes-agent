"""Bot Mode on the serving profile. Its permanent chat uses normal session streams and turns.

The `bot_relay.*` doors carry messages between agents on different connections of the desktop (main's
tui_gateway/methods_bot_relay.py): the desktop pushes each profile the agents on its OTHER connections, drains the
messages the profile's agents queued for them, carries each into the target's gateway, and writes the answer back
where the sender waits. The files are the serving profile's own (`hermes.tools.bots.relay`).
"""

import sqlite3
import time
from dataclasses import asdict
from typing import TYPE_CHECKING, Protocol

from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.config.views import BotModeSection
from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.bot_types import (
    RelayCount,
    RelayDeliver,
    RelayEnvelope,
    RelayEnvelopes,
    RelayReceipt,
    RelayReply,
    RelayRoster,
    TeammateDeliveries,
    TeammateDelivery,
)
from hermes.rpc.handlers import config_files
from hermes.rpc.handlers.profiles import roster_hidden, roster_history, roster_home
from hermes.rpc.handlers.records import session_of
from hermes.rpc.host import Busy, BusyElsewhere
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store import bot_chat, queries
from hermes.store.db import StoreError
from hermes.tools.bots import relay

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


class UnknownProfile(LookupError):
    """`bot_relay.deliver` named an agent this gateway does not serve."""


class BotHost(Protocol):
    """What only a gateway can answer, since it delivers between the Bot Chats it serves: the serving profile's open
    requests to its teammates, and a relayed message carried into one of its Bot Chats."""

    def deliveries(self, now: float) -> tuple[TeammateDelivery, ...]: ...

    def deliver(self, envelope: RelayDeliver) -> RelayReceipt: ...


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.BOTS_GET)(get_chat)
    handlers.add(m.BOTS_ACTIVITY)(activity)
    handlers.add(m.BOTS_OPEN)(open_chat)
    handlers.add(m.BOTS_DELIVERIES)(deliveries)
    handlers.add(m.BOT_RELAY_ROSTER)(relay_roster)
    handlers.add(m.BOT_RELAY_DRAIN)(relay_drain)
    handlers.add(m.BOT_RELAY_DELIVER)(relay_deliver)
    handlers.add(m.BOT_RELAY_REPLY)(relay_reply)


def relay_roster(call: Call[Services], params: RelayRoster) -> RelayCount:
    """Replace the agents on the desktop's other connections; rows that are not valid are dropped."""
    rows = [asdict(agent) for agent in params.agents]
    return RelayCount(count=relay.write_roster(call.services.home.path, rows, time.time()))


def relay_drain(call: Call[Services], params: m.Empty) -> RelayEnvelopes:
    """Claim the messages queued for other connections, and hand out again every claimed one not answered yet. One
    older than `bot_mode.envelope_ttl_seconds` (read at each drain, 0: never) is answered `queued_expired`."""
    home = call.services.home
    try:
        ttl = ConfigStore(home.path).load(lookup=config_files.environ(home).get).view(BotModeSection)
        seconds: float = ttl.envelope_ttl_seconds
    except (OSError, Unreadable):
        seconds = relay.ENVELOPE_TTL
    return RelayEnvelopes(envelopes=tuple(
        RelayEnvelope(id=e.id, created_at=e.created_at, from_profile=e.from_profile, from_handle=e.from_handle,
                      target_connection=e.target_connection, target_profile=e.target_profile,
                      target_handle=e.target_handle, message=e.message)
        for e in relay.drain(home.path, time.time(), seconds)))


def relay_deliver(call: Call[Services], params: RelayDeliver) -> RelayReceipt:
    if not relay.ENVELOPE_ID.match(params.id) or not relay.HANDLE.match(params.profile):
        raise Fail("invalid_params", "bot_relay.deliver needs a 32-character hex id and a profile name",
                   reason="invalid_params")
    host = call.services.bots
    if host is None:
        raise Fail("unsupported", "Only a running gateway delivers between agents; this profile's is not running.",
                   reason="runtime_unavailable")
    try:
        return host.deliver(params)
    except UnknownProfile as error:
        raise Fail("not_found", str(error), reason="unknown_profile") from error
    except (Busy, BusyElsewhere, KeyError, RuntimeError, StoreError, sqlite3.Error, OSError) as error:
        # Every way the target cannot take a message now is the one refusal the desktop carries again later.
        raise Fail("busy", f"The agent could not take the message now ({error}).",
                   reason="runtime_unavailable") from error


def relay_reply(call: Call[Services], params: RelayReply) -> m.Ok:
    """Keep the answer to envelope `id` for the agent that sent it; the first answer stands."""
    try:
        relay.write_reply(call.services.home.path, params.id.strip(), reply=params.reply, error=params.error,
                          reason=params.reason)
    except ValueError as error:
        raise Fail("invalid_params", str(error)) from error
    return m.Ok()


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
