"""Hosting this server inside another process: the per-profile gateway runs it beside its messaging
adapters, so a conversation reached from Telegram and from the desktop is one session with one
busy owner and one queue (`_live`).

- `start(home, engine=, observer=, platform_of=, recover=) -> App`: the server's services and dispatcher.
  `App.services.live` is the live registry (`send`, `interrupt`, `unqueue`, `respond`, `running`);
  `App.services.catalog` reads conversations; *observer* is told every event, typed.
- `serve_ws(app, host, port, token, ready)`: the WebSocket transport, as a coroutine on the host's
  loop; `record(home, ws_url, token)` publishes the endpoint `hermes gateway ensure/attach` reuse.
- `BusyElsewhere`, `Reused`: what `Live.send` raises when another process runs the session, or a
  request id is reused for other content.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from hermes.rpc._app import App, start
from hermes.rpc._daemon import record
from hermes.rpc._live import BusyElsewhere, Ended, Engine, Host, Job, Live
from hermes.rpc._streams import Observer
from hermes.store.admissions import Reused

if TYPE_CHECKING:
    from hermes.rpc.server import Dispatcher


async def serve_ws(app: App, host: str, port: int, token: str, ready: Callable[[str], None]) -> None:
    from hermes.rpc import _ws

    dispatcher: Dispatcher = app.dispatcher
    await _ws.run(dispatcher, host, port, token, ready)


__all__ = ["App", "BusyElsewhere", "Ended", "Engine", "Host", "Job", "Live", "Observer", "Reused", "record", "serve_ws",
           "start"]
