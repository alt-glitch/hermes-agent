"""execute_code. Its schema is generated: the description lists only the sandbox tools the session has."""


from collections.abc import Mapping

from hermes.core.json import JsonObject
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, availability, fragments
from hermes.tools.specs.terminal import terminal_available

_MODES = ("project", "strict")


def sandbox_available(ctx: SurfaceContext) -> bool:
    """Vercel requires the same runtime, SDK, disk and credential checks as its terminal."""
    return availability.terminal_backend(ctx) != "vercel_sandbox" or terminal_available(ctx)


def execution_mode(ctx: SurfaceContext) -> str:
    mode = str(availability.section(ctx, "code_execution").get("mode", "project")).strip().lower()
    return mode if mode in _MODES else "project"


def render_execute_code(fn: JsonObject, rctx: RenderContext) -> JsonObject:
    """A tool the session lacks (web off, say) must not appear, or the model keeps trying it."""
    text = fragments()["execute_code"]
    lines = "\n".join(doc for name, doc in text["doc_lines"] if name in rctx.available)
    description = text[execution_mode(rctx.surface)].replace("{tool_lines}", lines)
    return {"name": "execute_code", "description": description, "parameters": text["parameters"]}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("execute_code", "code_execution", s["execute_code"],
                 handler="hermes.tools.exec.code.handler:execute_code",
                 guard="hermes.tools.exec.code.handler:guard", available=sandbox_available,
                 render=render_execute_code, max_result_chars=100_000),
    )
