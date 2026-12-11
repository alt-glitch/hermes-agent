"""`plugin.call`: a client calling a method an enabled plugin declares (`[[rpc]]`), and the plugin's events
(`plugin.emit`) delivered on the session's stream as `plugin.event`.

Limits (`plans/plugins.md`, "From rpc (round 4)"): calls run on their own pool (`Lane.PLUGIN`); an event
reaches only a session the server already streams (a made-up id grows nothing) and carries at most
`PAYLOAD_LIMIT` bytes of JSON (the replay log is bounded by frame count, not bytes)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.server import Fail
from hermes.rpc.types import SessionId

if TYPE_CHECKING:
    from hermes.plugins.runtime.handle import Emit
    from hermes.rpc.assembly import Services
    from hermes.rpc.live.streams import Streams
    from hermes.rpc.server import Call, Handlers

log = logging.getLogger("hermes.rpc.plugins")
PAYLOAD_LIMIT = 64 * 1024   # bytes of a plugin event's payload, as JSON on the wire


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PLUGIN_CALL)(plugin_call)


def plugin_call(call: Call[Services], params: m.PluginCall) -> m.PluginResult:
    from hermes.plugins import has_any
    from hermes.plugins.bindings.rpc import NoSuchMethod, PluginRpcError, call_rpc

    home = call.services.home
    if not has_any(home):
        raise Fail("not_found", f"no plugin {params.plugin!r} is installed", path="$.plugin")
    from hermes.plugins.runtime.shared import shared

    plugins = shared(home, dict(os.environ), Path.cwd())
    plugins.emit = emitter(call.services.streams)
    try:
        result = call_rpc(plugins, params.plugin, params.method, params.params, session_id=params.session or "",
                          client=call.connection.client)
    except NoSuchMethod as missing:
        raise Fail("not_found", str(missing), path="$.method") from None
    except PluginRpcError as error:
        raise Fail("invalid_params", str(error), path="$.params") from None
    return m.PluginResult(result=result)


def emitter(streams: Streams) -> Emit:
    """`plugin.emit` for this server: True when the event went out on the session's stream."""

    def emit(session_id: str, plugin: str, event: str, payload: Any) -> bool:
        try:
            size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode())
        except (TypeError, ValueError):
            log.warning("plugin %s: event %s dropped: its payload is not JSON", plugin, event)
            return False
        if size > PAYLOAD_LIMIT:
            log.warning("plugin %s: event %s dropped: %d bytes, over %d", plugin, event, size, PAYLOAD_LIMIT)
            return False
        sent = streams.emit_existing(SessionId(session_id), ev.PluginEvent(plugin=plugin, event=event,
                                                                           payload=payload))
        return sent is not None

    return emit
