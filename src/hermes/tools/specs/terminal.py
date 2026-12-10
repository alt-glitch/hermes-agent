"""terminal, process_manage."""
from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.tools.specs import RenderContext, _host, fragments
from hermes.tools.types import SurfaceContext, ToolContext, ToolSpec

if TYPE_CHECKING:
    from hermes.tools.approval import Request

_M = "hermes.tools.specs.terminal"
_FILE_TOOLS = frozenset({"read_file", "search_files", "patch", "write_file"})


def terminal_available(ctx: SurfaceContext) -> bool:
    """The configured backend can run commands. Only the local backend exists in this build, so a
    session configured for another backend gets no terminal rather than one that runs on the host it
    meant to sandbox."""
    return _host.terminal_backend(ctx) == "local"


def render_terminal(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Steer file work to the file tools only when the session has all of them, and name execute_code
    only when it is there: a terminal-only session keeps the shell as its file route."""
    if not rctx.available >= _FILE_TOOLS:
        return fn
    text = fragments()["terminal"]
    hint = text["file_tools_hint"] + (text["execute_code_hint"] if "execute_code" in rctx.available else "") + "."
    return {**fn, "description": fn.get("description", "") + hint}


def terminal_guard(args: Mapping[str, Any], ctx: ToolContext) -> Request | None:
    """The command line the approval gate must clear before `terminal` runs it."""
    from hermes.tools.approval import Kind, Request

    command = args.get("command")
    if not isinstance(command, str) or not command.strip():
        return None
    return Request(Kind.COMMAND, command, isolated=_host.terminal_isolated(ctx))


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("terminal", "terminal", s["terminal"], handler="hermes.tools.exec.terminal:terminal",
                 available=f"{_M}:terminal_available", render=f"{_M}:render_terminal", max_result_chars=100_000,
                 guard=f"{_M}:terminal_guard"),
        ToolSpec("process_manage", "terminal", s["process_manage"]),
    )
