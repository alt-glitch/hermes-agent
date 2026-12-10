"""terminal, process_manage."""
from __future__ import annotations

from typing import Any

from hermes.tools.specs import RenderContext, _host, fragments
from hermes.tools.types import SurfaceContext, ToolSpec

_M = "hermes.tools.specs.terminal"
_FILE_TOOLS = frozenset({"read_file", "search_files", "patch", "write_file"})


def terminal_available(ctx: SurfaceContext) -> bool:
    """The configured backend can run here, judged from configuration, PATH and the package
    provisioner only (no subprocess). A backend that cannot run gives no terminal rather than one
    that runs on the host it meant to sandbox."""
    from hermes.tools.exec.policy import PolicyError, policy, unavailable

    try:
        chosen = policy(ctx.config, ctx.environ)
    except PolicyError:
        return True     # the call itself reports the bad value, in main's words
    return unavailable(chosen, ctx.environ, ctx.packages, lambda name: _host.which(ctx, name)) is None


def render_terminal(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Steer file work to the file tools only when the session has all of them, and name execute_code
    only when it is there: a terminal-only session keeps the shell as its file route."""
    if not rctx.available >= _FILE_TOOLS:
        return fn
    text = fragments()["terminal"]
    hint = text["file_tools_hint"] + (text["execute_code_hint"] if "execute_code" in rctx.available else "") + "."
    return {**fn, "description": fn.get("description", "") + hint}


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("terminal", "terminal", s["terminal"], handler="hermes.tools.exec.terminal:terminal",
                 available=f"{_M}:terminal_available", render=f"{_M}:render_terminal", max_result_chars=100_000),
        ToolSpec("process_manage", "terminal", s["process_manage"],
                 handler="hermes.tools.exec.process_manage:process_manage"),
    )
