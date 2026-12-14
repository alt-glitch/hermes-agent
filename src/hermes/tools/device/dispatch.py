"""One `device="user"` tool call on the user's computer: the dispatch seam around a device-capable handler.

A call without `device` (or with `device="agent"`) runs as before. A `device="user"` call: finds the conversation's
route; answers `main`'s turned-off or not-connected sentence when it cannot reach the computer; asks
`device.authorize` (reusing the chat's live session grant) and answers the declined sentence on a no; then runs the
SAME handler with the call bound to the device (`ToolContext.device_call`), whose environment is the `device`
backend in its own slot (its own shell state and cwd; the agent's terminal is untouched), so the terminal and every
file tool act on the user's computer through `device.exec`. A once-grant is released when the call ends, or kept
while a background process the call started may still be read. `main`'s `tools/user_device/dispatch.py`.
"""

import contextlib
import json
from collections.abc import Callable, Mapping
from dataclasses import replace

from hermes.core.json import JsonObject
from hermes.core.units import seconds
from hermes.tools.device.route import CallGrant, DeviceCall, DeviceRequestError, DeviceRoute
from hermes.tools.exec.environment import device_backend, existing_processes
from hermes.tools.files.patch import is_v4a
from hermes.tools.registry.types import Status, ToolContext, ToolOutcome

NOT_CONNECTED_ERROR = (
    "The user's computer is not connected right now: the Hermes Desktop app with \"Execution on this "
    "computer\" turned on must be open and connected to this chat. Ask the user to open it, or use "
    "device=\"agent\".")
WITHDRAWN_ERROR = (
    "The user turned off \"Execution on this computer\" for you in the Hermes Desktop app, so nothing can run on "
    "their computer right now. Tell them they can turn it back on in your agent settings (Safety ▸ Your "
    "computer), or use device=\"agent\".")
_AUTHORIZE_TIMEOUT_S = seconds(600)  # an Ask-every-time card waits for the person
_RELEASE_TIMEOUT_S = seconds(10)
_DETAIL_MAX = 1_000_000       # the consent card scrolls; the contract's cap
_SUMMARY_MAX = 500


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit - 80] + f"\n… ({len(text) - limit + 80} more characters not shown)"


def _terminal(args: Mapping[str, object]) -> tuple[str, str]:
    command = str(args.get("command") or "")
    where = f" in {args['workdir']}" if args.get("workdir") else ""
    verb = "Start a background command" if args.get("background") else "Run a command"
    first = command.strip().splitlines()[0] if command.strip() else ""
    return f"{verb}{where}: {first}", command


def _patch(args: Mapping[str, object]) -> tuple[str, str]:
    if is_v4a(args):  # the shape the tool itself will apply, read the same way
        return "Apply a patch", str(args.get("patch") or "")
    return (f"Edit {args.get('path') or ''}",
            f"--- replace ---\n{args.get('old_string') or ''}\n--- with ---\n{args.get('new_string') or ''}")


_DESCRIBE: dict[str, Callable[[Mapping[str, object]], tuple[str, str]]] = {
    "terminal": _terminal,
    "read_file": lambda a: (f"Read {a.get('path') or ''}", str(a.get("path") or "")),
    "write_file": lambda a: (f"Write {a.get('path') or ''}", str(a.get("content") or "")),
    "patch": _patch,
    "search_files": lambda a: (f"Search {a.get('path') or '.'} for {a.get('pattern') or ''}",
                               json.dumps(dict(a), ensure_ascii=False)),
}
"""tool -> (args -> (one-line summary, the full detail the consent card shows))"""


def describe(name: str, args: Mapping[str, object]) -> tuple[str, str]:
    summary, detail = _DESCRIBE.get(name, lambda a: (f"Use {name}", json.dumps(dict(a), ensure_ascii=False)))(args)
    return _clip(summary, _SUMMARY_MAX), _clip(detail, _DETAIL_MAX)


def _failure(message: str) -> str:
    return json.dumps({"success": False, "error": message}, ensure_ascii=False)


def _tool_error(message: str) -> str:
    return json.dumps({"error": message}, ensure_ascii=False)


class _Refused(Exception):
    def __init__(self, result: str) -> None:
        super().__init__(result)
        self.result = result


def _authorize(route: DeviceRoute, name: str, args: Mapping[str, object], ctx: ToolContext,
               cancelled: Callable[[], bool]) -> tuple[str, bool]:
    """`(grant, once)` for this call; raises `_Refused` with the tool result otherwise."""
    if grant := route.grants.session_grant():
        return grant, False
    summary, detail = describe(name, args)
    params: JsonObject = {"device_id": route.device.device_id, "tool": name, "summary": summary, "detail": detail}
    if ctx.call_id:
        params["tool_call_id"] = ctx.call_id[:200]
    try:
        answer = route.request("device.authorize", params, timeout=_AUTHORIZE_TIMEOUT_S, cancelled=cancelled)
    except DeviceRequestError as exc:
        if exc.code == 0 and not route.connected():
            raise _Refused(_failure(NOT_CONNECTED_ERROR)) from exc
        raise _Refused(_failure(f"The user's computer did not allow this action ({exc.message}).")) from exc
    grant = answer.get("grant")
    if not isinstance(grant, str) or not grant or answer.get("denied"):
        reason = answer.get("reason")
        why = (" because \"Execution on this computer\" is turned off for you in the Hermes Desktop app"
               if reason == "off" else f" ({reason})" if reason else "")
        raise _Refused(_failure(
            f"The user declined to let you {summary[:1].lower()}{summary[1:]} on their computer{why}. "
            "Do not retry the same action there unless the user asks; ask them, or use device=\"agent\"."))
    if answer.get("scope") == "session":
        route.grants.keep_session(grant, answer.get("expires_in_s"))
        return grant, False
    return grant, True


def _running(ctx: ToolContext) -> set[str]:
    procs = existing_processes(ctx.state)
    return {proc.id for proc in procs.all() if proc.running and proc.backend == "device"} if procs else set()


def dispatch(name: str, args: Mapping[str, object], ctx: ToolContext,
             call: Callable[[Mapping[str, object], ToolContext], ToolOutcome]) -> ToolOutcome:
    """Run `call(args, ctx)` (the handler) where *args*' `device` says."""
    if "device" not in args:
        return call(args, ctx)
    rest = {key: value for key, value in args.items() if key != "device"}
    device = args["device"]
    if device in (None, "", "agent"):
        return call(rest, ctx)
    if device != "user":
        return ToolOutcome(_tool_error(f"device must be \"agent\" or \"user\", not {device!r}."), Status.INVALID)
    route = ctx.user_device
    if route is None or name not in route.device.tool_names:
        return ToolOutcome(_tool_error(f"device=\"user\" is not available for {name} in this session: no computer of "
                                       "the user's is connected to it. Use device=\"agent\"."), Status.INVALID)
    if route.withdrawn:  # Off: answered here, before any request reaches the app
        return ToolOutcome(_failure(WITHDRAWN_ERROR), Status.DENIED)
    if not route.connected():
        return ToolOutcome(_failure(NOT_CONNECTED_ERROR), Status.ERROR)

    def stopped() -> bool:
        return ctx.cancel.is_set

    try:
        grant, once = _authorize(route, name, rest, ctx, stopped)
    except _Refused as refused:
        return ToolOutcome(refused.result, Status.DENIED)
    renewed: list[str] = []

    def reauthorize(cancelled: Callable[[], bool]) -> str | None:
        try:
            fresh, fresh_once = _authorize(route, name, rest, ctx, lambda: stopped() or cancelled())
        except _Refused:
            return None
        if fresh_once:
            renewed.append(fresh)
        return fresh

    held = CallGrant(grant, reauthorize)
    # The user's computer: no checkpoints of this host's directories, no host edit publication.
    bound = DeviceCall(route, held)
    on_device = replace(ctx, device_call=bound, mutations=None, edited=None)
    before = _running(ctx)
    try:
        with device_backend(ctx, bound).calling(held):
            return call(rest, on_device)
    finally:
        held.active = False
        # A process the call left running (background=true, or a trailing `&` the terminal promoted) is polled and
        # killed later under the call's grant: keep it, whatever the arguments said.
        keep = bool(_running(ctx) - before)
        for used in ([grant] if once else []) + renewed:
            if keep:
                route.grants.keep_for_background(used)
            else:
                _release(route, used)


def _release(route: DeviceRoute, grant: str) -> None:
    with contextlib.suppress(DeviceRequestError):  # the app forgets a once-grant on its own when it expires
        route.request("device.release", {"device_id": route.device.device_id, "grant": grant},
                      timeout=_RELEASE_TIMEOUT_S, cancelled=lambda: False)
