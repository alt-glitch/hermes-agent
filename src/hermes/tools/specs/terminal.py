"""terminal, process_manage."""

from collections.abc import Mapping

from hermes.core.json import JsonObject, as_str
from hermes.tools.approval import Kind, Request
from hermes.tools.exec.policy import PolicyError, isolated, policy, unavailable
from hermes.tools.registry.types import SurfaceContext, ToolContext, ToolSpec
from hermes.tools.specs import RenderContext, availability, fragments

_FILE_TOOLS = frozenset({"read_file", "search_files", "patch", "write_file"})


def terminal_available(ctx: SurfaceContext) -> bool:
    """The configured backend can run here, judged from configuration, PATH and the package
    provisioner only (no subprocess). A backend that cannot run gives no terminal rather than one
    that runs on the host it meant to sandbox."""
    try:
        chosen = policy(ctx.config, ctx.environ)
    except PolicyError:
        return True     # the call itself reports the bad value, in main's words
    return unavailable(chosen, ctx.environ, ctx.packages, lambda name: availability.which(ctx, name),
                       ctx.terminals) is None


def render_terminal(fn: JsonObject, rctx: RenderContext) -> JsonObject:
    """Steer file work to the file tools only when the session has all of them, and name execute_code
    only when it is there: a terminal-only session keeps the shell as its file route."""
    if not rctx.available >= _FILE_TOOLS:
        return fn
    text = fragments()["terminal"]
    hint = text["file_tools_hint"] + (text["execute_code_hint"] if "execute_code" in rctx.available else "") + "."
    return {**fn, "description": (as_str(fn.get("description")) or "") + hint}


def terminal_guard(args: Mapping[str, object], ctx: ToolContext) -> Request | None:
    """The command line the approval gate must clear before `terminal` runs it."""
    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    # A command for the user's own computer is never sandboxed, whatever the agent's own backend is.
    on_device = args.get("device") == "user"
    return Request(Kind.COMMAND, command, isolated=not on_device and isolated(ctx.config, ctx.environ))


def terminal_floor(args: Mapping[str, object], ctx: ToolContext) -> float | None:
    """How long a `terminal` call blocks (`main`'s `_terminal_deadline_floor`): a foreground command its `timeout`,
    else `terminal.timeout`; a background one, or a timeout over the foreground cap (sent to the background), returns
    at once."""
    if args.get("background"):
        return None
    raw = args.get("timeout")
    try:
        requested = int(raw) if isinstance(raw, (int, float, str)) and raw else 0
    except ValueError:
        requested = 0
    try:
        chosen = policy(ctx.config, ctx.environ)
    except PolicyError:
        return None
    if requested > chosen.max_foreground_timeout:
        return None
    return float(requested) if requested > 0 else float(chosen.timeout)


def process_floor(args: Mapping[str, object], ctx: ToolContext) -> float | None:
    """How long a `process_manage` call blocks (`main`'s `process_deadline_floor`): only `wait` does, for its
    `timeout` capped at `terminal.timeout`, or that cap when it asks for none."""
    if args.get("action") != "wait":
        return None
    try:
        cap = float(policy(ctx.config, ctx.environ).timeout)
    except PolicyError:
        cap = 180.0
    raw = args.get("timeout")
    if raw is None:
        return cap
    try:
        requested = float(raw) if isinstance(raw, (int, float, str)) and not isinstance(raw, bool) else cap
    except ValueError:
        return cap
    return min(requested, cap) if requested > 0 else None


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("terminal", "terminal", s["terminal"], handler="hermes.tools.exec.terminal:terminal",
                 available=terminal_available, render=render_terminal, max_result_chars=100_000,
                 guard=terminal_guard, deadline_floor=terminal_floor),
        ToolSpec("process_manage", "terminal", s["process_manage"],
                 handler="hermes.tools.exec.processes_tool:process_manage", deadline_floor=process_floor),
    )
