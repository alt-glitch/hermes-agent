"""terminal, process_manage."""
from __future__ import annotations

from typing import Any

from hermes_agent.tools.specs import RenderContext, _host, fragments
from hermes_agent.tools.types import SurfaceContext, ToolSpec

_M = "hermes_agent.tools.specs.terminal"
_FILE_TOOLS = frozenset({"read_file", "search_files", "patch", "write_file"})


def terminal_available(ctx: SurfaceContext) -> bool:
    """The configured backend can run commands. Only the local backend exists in this build, so a
    session configured for another backend gets no terminal rather than one that runs on the host it
    meant to sandbox (the old ssh check needed only host and user; its executor is not ported)."""
    return _host.terminal_backend(ctx) == "local"


def render_terminal(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Steer file work to the file tools only when the session has all of them, and name execute_code
    only when it is there: a terminal-only session keeps the shell as its file route."""
    if not _FILE_TOOLS <= rctx.available:
        return fn
    text = fragments()["terminal"]
    hint = text["file_tools_hint"] + (text["execute_code_hint"] if "execute_code" in rctx.available else "") + "."
    return {**fn, "description": fn.get("description", "") + hint}


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("terminal", "terminal", s["terminal"], handler="hermes_agent.tools.exec.terminal:terminal",
                 available=f"{_M}:terminal_available", render=f"{_M}:render_terminal", max_result_chars=100_000),
        ToolSpec("process_manage", "terminal", s["process_manage"]),
    )
