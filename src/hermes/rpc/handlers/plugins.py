"""`plugin.call`: a client calling a method an enabled plugin declares (`[[rpc]]`), and the plugin's events
(`plugin.emit`) delivered on the session's stream as `plugin.event`."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.rpc import events as ev
from hermes.rpc import methods as m
from hermes.rpc.server import Fail
from hermes.rpc.types import SessionId

if TYPE_CHECKING:
    from hermes.rpc._app import Services
    from hermes.rpc.server import Call, Handlers


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PLUGIN_CALL)(plugin_call)


def plugin_call(call: Call[Services], params: m.PluginCall) -> m.PluginResult:
    from hermes.plugins import has_any
    from hermes.plugins._bind_rpc import NoSuchMethod, PluginRpcError, call_rpc

    home = call.services.home
    if not has_any(home):
        raise Fail("not_found", f"no plugin {params.plugin!r} is installed", path="$.plugin")
    from hermes.plugins._shared import shared

    plugins = shared(home, dict(os.environ), Path.cwd())
    streams = call.services.streams

    def emit(session_id: str, plugin: str, event: str, payload: Any) -> bool:
        return streams.emit(SessionId(session_id), ev.PluginEvent(plugin=plugin, event=event, payload=payload)) > 0

    plugins.emit = emit
    try:
        result = call_rpc(plugins, params.plugin, params.method, params.params, session_id=params.session or "",
                          client=call.connection.client)
    except NoSuchMethod as missing:
        raise Fail("not_found", str(missing), path="$.method") from None
    except PluginRpcError as error:
        raise Fail("invalid_params", str(error), path="$.params") from None
    return m.PluginResult(result=result)
