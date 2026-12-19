"""The `device` property on the device-capable tools of a conversation whose user declared a computer.

Applied to copies of the wire definitions, idempotently: without a device the property is removed (a pin written
while one was declared), with one the tool gets exactly the bytes `main` gives it.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace

from hermes.core.json import JsonObject, JsonValue, as_object
from hermes.tools.device.descriptor import DEVICE_TOOL_NAMES, UserDevice
from hermes.tools.registry.surface import ToolSurface


def device_property(device: UserDevice, host: str) -> JsonObject:
    """`main`'s schema for the argument; *host* is `agent_host_summary` of the agent's own backend."""
    return {
        "type": "string",
        "enum": ["agent", "user"],
        "description": (
            f"Which computer to act on. \"agent\" (default): the machine you run on ({host}). "
            f"\"user\": the user's own computer ({device.os_version or device.os}, via the Hermes Desktop app; see "
            "\"User's computer\" in the system prompt)."),
    }


def _properties(tool: Mapping[str, object]) -> tuple[JsonObject, JsonObject, JsonObject]:
    function = as_object(tool.get("function")) or {}
    params = as_object(function.get("parameters")) or {}
    return function, params, as_object(params.get("properties")) or {}


def _with_device(tool: Mapping[str, object], prop: JsonObject | None) -> Mapping[str, object]:
    function, params, properties = _properties(tool)
    if (prop is None and "device" not in properties) or (prop is not None and properties.get("device") == prop):
        return tool
    rest: dict[str, JsonValue] = {key: value for key, value in properties.items() if key != "device"}
    if prop is not None:
        rest["device"] = dict(prop)
    return {**tool, "function": {**function, "parameters": {**params, "properties": rest}}}


def offer(tools: Sequence[Mapping[str, object]], device: UserDevice | None,
          host: str) -> tuple[Mapping[str, object], ...]:
    """*tools* (wire definitions) with `device` on the device-capable ones for *device*, or removed without one."""
    offered = set(device.tool_names) if device is not None else set()
    prop = device_property(device, host) if device is not None else None
    out: list[Mapping[str, object]] = []
    for tool in tools:
        name = _properties(tool)[0].get("name")
        if name in offered:
            out.append(_with_device(tool, prop))
        elif name in DEVICE_TOOL_NAMES or name == "computer_use":
            out.append(_with_device(tool, None))
        else:
            out.append(tool)
    return tuple(out)


def offered(surface: ToolSurface, device: UserDevice | None, host: str) -> ToolSurface:
    """*surface* with the `device` property for *device* (or without it): the same object when nothing changes, so
    a conversation without a device keeps its pinned bytes."""
    tools, reachable = offer(surface.tools, device, host), offer(surface.reachable, device, host)
    if tools == surface.tools and reachable == surface.reachable:
        return surface
    return replace(surface, tools=tools, reachable=reachable)
