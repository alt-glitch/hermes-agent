"""The presets the desktop's Subagents settings read and change (`main`'s dashboard routes
`/api/plugins/advanced-delegation/presets`, as RPC methods). Names only cross: a snapshot may hold credentials."""

from collections.abc import Mapping
from typing import Any

from hermes_plugin import Plugin, PluginError, RpcCall, RpcError

from . import store


def state(plugin: Plugin) -> dict[str, Any]:
    view = store.section(plugin)
    return {"names": store.list_presets(plugin, view), "active": store.active_preset(plugin, view)}


def listing(params: Mapping[str, Any], call: RpcCall) -> dict[str, Any]:
    try:
        return state(call.plugin)
    except PluginError as exc:
        raise RpcError(str(exc)) from exc


def change(params: Mapping[str, Any], call: RpcCall) -> dict[str, Any]:
    """`{action: save|use|rename|delete, name, new_name, overwrite}`; the state after it."""
    plugin = call.plugin
    action, name = params.get("action"), params.get("name")
    if action not in ("save", "use", "rename", "delete") or not isinstance(name, str):
        raise RpcError("action must be save, use, rename or delete, with a name")
    unknown = set(params) - {"action", "name", "new_name", "overwrite"}
    if unknown:
        raise RpcError(f"unknown field {sorted(unknown)[0]!r}")
    try:
        if action == "save":
            store.save_preset(plugin, name, overwrite=params.get("overwrite") is True)
        elif action == "use":
            store.use_preset(plugin, name)
        elif action == "rename":
            store.rename_preset(plugin, name, str(params.get("new_name") or ""))
        else:
            store.delete_preset(plugin, name)
        return state(plugin)
    except PluginError as exc:
        raise RpcError(" ".join(str(exc).split())) from exc
