"""Hosting this server inside another process: the per-profile gateway runs it beside its messaging
adapters, so a conversation reached from Telegram and from the desktop is one session with one
busy owner and one queue (`live.sessions`).

- `start(home, engine=, observer=, platform_of=, recover=) -> App`: the server's services and dispatcher.
  `App.services.live` is the live registry (`send`, `interrupt`, `unqueue`, `respond`, `running`);
  `App.services.catalog` reads conversations; *observer* is told every event, typed.
- `serve_ws(app, host, port, token, ready)`: the WebSocket transport, as a coroutine on the host's
  loop; `record(home, ws_url, token)` publishes the endpoint `hermes gateway ensure/attach` reuse.
- `Busy`, `BusyElsewhere`, `Reused`, `OnHold`: `Live.send` refused a manual summary in progress, another
  process holding the session, a request id reused for other content, or (a pausable input) `hermes pause`.
- `spawn(home)`: start the gateway serving *home* in the background without waiting for it (a restarting
  gateway's successor).
"""

from collections.abc import Callable
from typing import TYPE_CHECKING

from hermes.rpc.assembly import App, start
from hermes.rpc.live.sessions import Busy, BusyElsewhere, Ended, Engine, Host, Job, Live, OnHold
from hermes.rpc.live.streams import Observer
from hermes.rpc.transport.daemon import record, spawn
from hermes.store.admissions import Reused

if TYPE_CHECKING:
    from hermes.rpc.server import Dispatcher


async def serve_ws(app: App, host: str, port: int, token: str, ready: Callable[[str], None], *,
                   peers: Callable[[str], App | None] | None = None) -> None:
    from hermes.rpc.transport import websocket

    def routed(profile: str) -> Dispatcher | None:
        if profile == app.services.home.profile.name:
            return app.dispatcher
        peer = peers(profile) if peers is not None else None
        return peer.dispatcher if peer is not None else None

    await websocket.run(app.dispatcher, host, port, token, ready, routed=routed)


__all__ = ["App", "Busy", "BusyElsewhere", "Ended", "Engine", "Host", "Job", "Live", "Observer", "OnHold", "Reused", "record",
           "serve_ws", "spawn", "start"]
