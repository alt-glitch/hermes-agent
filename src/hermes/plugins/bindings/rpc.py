"""Plugin RPC methods (`[[rpc]]`), called by clients as `plugin.call {plugin, method, params, session?}`.

The handler runs under the hook deadline (a client is waiting on the connection) through the call boundary.
`RpcError` from the plugin is the client's `invalid_params`; anything else it raises is reported with the
plugin named. A plugin that needs longer answers at once and sends the result later with `plugin.emit`
(hermes-tern's chart and figure checks do).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from hermes.plugins.runtime.host import Plugins


class NoSuchMethod(Exception):
    pass


class PluginRpcError(Exception):
    pass


def call_rpc(plugins: Plugins, plugin_id: str, method: str, params: Any, *, session_id: str = "",
             client: str = "") -> Any:
    from hermes_plugin import RpcCall, RpcError

    from hermes.plugins.runtime.call import Failed

    entry = plugins.entry(plugin_id)
    if entry is None or not entry.usable or entry.manifest is None:
        raise NoSuchMethod(f"no enabled plugin {plugin_id!r}")
    row = next((r for r in entry.manifest.rpc if r.method == method), None)
    if row is None:
        raise NoSuchMethod(f"plugin {plugin_id} has no method {method!r}")
    call = RpcCall(method=method, plugin=plugins.activation(plugin_id).handle, session_id=session_id, client=client)
    result = plugins.call(plugin_id, row.handler, params if params is not None else {}, call,
                          deadline=plugins.hook_timeout)
    if isinstance(result, Failed):
        if isinstance(result.error, (RpcError, ValueError)):
            raise PluginRpcError(str(result.error))
        raise PluginRpcError(f"plugin {plugin_id} failed in {method}: {result.reason}")
    return result
