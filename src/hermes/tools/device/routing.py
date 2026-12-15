"""Where a device-capable tool's call runs, by its `device` argument; nothing here loads a handler.

No `device` (or `device="agent"`): the call runs here as before, the argument dropped. `device="user"`: refused with
`main`'s sentences when the conversation has no route to the user's computer, the person turned it off, or the
Desktop is not connected; otherwise handed to the conversation's `ToolContext.device_dispatch`
(`hermes.tools.device.dispatch.run_on_device`: consent, then the same handler on that computer). A context with no
dispatcher refuses too: a `device="user"` call never runs on this host. `main`'s `tools/user_device/dispatch.py`.
"""

import json
from collections.abc import Mapping

from hermes.tools.registry.types import BoundHandler, Status, ToolContext, ToolOutcome

NOT_CONNECTED_ERROR = (
    "The user's computer is not connected right now: the Hermes Desktop app with \"Execution on this "
    "computer\" turned on must be open and connected to this chat. Ask the user to open it, or use "
    "device=\"agent\".")
WITHDRAWN_ERROR = (
    "The user turned off \"Execution on this computer\" for you in the Hermes Desktop app, so nothing can run on "
    "their computer right now. Tell them they can turn it back on in your agent settings (Safety ▸ Your "
    "computer), or use device=\"agent\".")


def failure(message: str) -> str:
    return json.dumps({"success": False, "error": message}, ensure_ascii=False)


def tool_error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


def route_call(name: str, args: Mapping[str, object], ctx: ToolContext, call: BoundHandler) -> ToolOutcome:
    """Run `call(args, ctx)` (the handler) where *args*' `device` says."""
    if "device" not in args:
        return call(args, ctx)
    rest = {key: value for key, value in args.items() if key != "device"}
    device = args["device"]
    if device in (None, "", "agent"):
        return call(rest, ctx)
    if device != "user":
        return ToolOutcome(tool_error(f"device must be \"agent\" or \"user\", not {device!r}."), Status.INVALID)
    route = ctx.user_device
    if route is None or name not in route.device.tool_names or ctx.device_dispatch is None:
        return ToolOutcome(tool_error(f"device=\"user\" is not available for {name} in this session: no computer of "
                                      "the user's is connected to it. Use device=\"agent\"."), Status.INVALID)
    if route.withdrawn:  # Off: answered here, before any request reaches the app
        return ToolOutcome(failure(WITHDRAWN_ERROR), Status.DENIED)
    if not route.connected():
        return ToolOutcome(failure(NOT_CONNECTED_ERROR), Status.ERROR)
    return ctx.device_dispatch(name, rest, route, ctx, call)
