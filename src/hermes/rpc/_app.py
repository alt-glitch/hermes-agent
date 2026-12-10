"""One server process: its services (bound to one profile home), its handlers, its dispatcher.

Everything is built once in `start` and passed down; nothing is reached for. The epoch is new
for each process, so a client's cursor from a previous process gets a `reset`.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from importlib import metadata
from typing import TYPE_CHECKING, Any

from hermes.rpc import methods
from hermes.rpc._streams import Observer, Streams
from hermes.rpc.server import Call, Connection, Dispatcher, Fail, Handlers
from hermes.rpc.types import Epoch

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc._live import Ended, Engine, Host, Job, Live
    from hermes.rpc.handlers._attachments import Attachments
    from hermes.store.catalog import Catalog
    from hermes.store.db import Database


@dataclass
class Services:
    home: Home
    epoch: Epoch
    streams: Streams
    state: Database
    catalog: Catalog
    live: Live
    attachments: Attachments
    version: str
    started: float = field(default_factory=time.time)


@dataclass
class App:
    services: Services
    dispatcher: Dispatcher[Services]

    def close(self) -> None:
        live = self.services.live
        live.close()
        live.join(timeout=10)
        self.dispatcher.shutdown()
        if isinstance(live.engine, _Engine):
            live.engine.close()
        self.services.state.close()


def start(home: Home, *, engine: Engine | None = None, observer: Observer | None = None,
          platform_of: Callable[[str], str | None] | None = None) -> App:
    """Build the server for *home*. *engine* replaces the agent (tests); *observer* is told every
    event typed, from before the first recovered turn starts, and *platform_of* names the platform
    a session's source runs as (an in-process host: the messaging gateway)."""
    from hermes.rpc._busy import SessionLeases
    from hermes.rpc._live import Live
    from hermes.rpc.handlers import table
    from hermes.rpc.handlers._attachments import Attachments
    from hermes.store.admissions import Admissions
    from hermes.store.catalog import Catalog
    from hermes.store.sessions import open_state

    epoch = Epoch(uuid.uuid4().hex[:16])
    state = open_state(home.path)
    streams, catalog = Streams(epoch, observer=observer), Catalog(state)
    engine = engine or _Engine(home, catalog, platform_of)
    attachments = Attachments(home)
    live = Live(streams, Admissions(state), engine, epoch=int(epoch[:8], 16), attachments=attachments.resolve,
                leases=SessionLeases(home.path))
    services = Services(home=home, epoch=epoch, streams=streams, state=state, catalog=catalog, live=live,
                        attachments=attachments, version=_version())
    live.recover()
    handlers: Handlers[Services] = table()
    _connection_verbs(handlers)
    dispatcher = Dispatcher(handlers, services, lambda connection, params: _hello(services, connection, params),
                            services.streams)
    return App(services, dispatcher)


class _Engine:
    """The agent adapter, imported on the first turn: `hermes.agent` costs ~65 ms to import, which a
    client that only lists sessions should not wait for before `hello`."""

    def __init__(self, home: Home, catalog: Catalog, platform_of: Callable[[str], str | None] | None) -> None:
        self.home, self.catalog, self.platform_of = home, catalog, platform_of
        self._engine: Any = None
        self._lock = threading.Lock()

    def run(self, job: Job, host: Host) -> Ended:
        with self._lock:
            if self._engine is None:
                from hermes.rpc._agent import AgentEngine

                self._engine = AgentEngine(home=self.home, catalog=self.catalog)
                if self.platform_of is not None:
                    self._engine.platform_of = self.platform_of
        return self._engine.run(job, host)

    def close(self) -> None:
        if self._engine is not None:
            self._engine.close()


def _hello(services: Services, connection: Connection, params: methods.HelloParams) -> methods.Hello:
    if params.protocol != methods.PROTOCOL:
        raise Fail("protocol", f"this server speaks protocol {methods.PROTOCOL}, the client {params.protocol}",
                   server=methods.PROTOCOL)
    connection.client, connection.ready = params.client, True
    return methods.Hello(protocol=methods.PROTOCOL, epoch=services.epoch, server_version=services.version,
                         profile=services.home.profile.name, home=str(services.home.path), pid=os.getpid())


def _connection_verbs(handlers: Handlers[Services]) -> None:
    @handlers.add(methods.PING)
    def ping(call: Call[Services], params: methods.Empty) -> methods.Ok:
        return methods.Ok()

    @handlers.add(methods.SESSION_FOLLOW)
    def follow(call: Call[Services], params: methods.Follow) -> methods.Following:
        streams = call.services.streams
        head = streams.follow(params.session, call.connection, params.epoch, params.after)
        return methods.Following(epoch=streams.epoch, head=head)

    @handlers.add(methods.SESSION_UNFOLLOW)
    def unfollow(call: Call[Services], params: methods.Unfollow) -> methods.Ok:
        call.services.streams.unfollow(params.session, call.connection)
        return methods.Ok()


def _version() -> str:
    try:
        return metadata.version("hermes-agent")
    except metadata.PackageNotFoundError:
        return "0.0.0"
