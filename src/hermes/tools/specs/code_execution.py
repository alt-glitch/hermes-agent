"""execute_code. Its schema is generated: the description lists only the sandbox tools the session has."""
from __future__ import annotations

from typing import Any

from hermes.tools.specs import RenderContext, availability, fragments
from hermes.tools.registry.types import SurfaceContext, ToolSpec

_M = "hermes.tools.specs.code_execution"
_MODES = ("project", "strict")


def sandbox_available(ctx: SurfaceContext) -> bool:
    """Available unless the vercel_sandbox backend is selected: its requirement check (runtime, disk,
    SDK, credentials) is not in this build, and neither is that backend."""
    return availability.terminal_backend(ctx) != "vercel_sandbox"


def execution_mode(ctx: SurfaceContext) -> str:
    mode = str(availability.section(ctx, "code_execution").get("mode", "project")).strip().lower()
    return mode if mode in _MODES else "project"


def render_execute_code(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """A tool the session lacks (web off, say) must not appear, or the model keeps trying it."""
    text = fragments()["execute_code"]
    lines = "\n".join(doc for name, doc in text["doc_lines"] if name in rctx.available)
    description = text[execution_mode(rctx.surface)].replace("{tool_lines}", lines)
    return {"name": "execute_code", "description": description, "parameters": text["parameters"]}


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("execute_code", "code_execution", s["execute_code"], handler="hermes.tools.exec.code.handler:execute_code",
                 guard="hermes.tools.exec.code.handler:guard", available=f"{_M}:sandbox_available",
                 render=f"{_M}:render_execute_code", max_result_chars=100_000),
    )
