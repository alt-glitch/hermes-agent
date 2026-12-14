"""execute_code. Its schema is generated: the description lists only the sandbox tools the session has."""


from collections.abc import Mapping

from hermes.core.json import JsonObject
from hermes.core.scalars import parse_bool
from hermes.tools import registry
from hermes.tools.exec.code import signatures
from hermes.tools.exec.code.signatures import EXCLUDED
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


def code_mode(ctx: SurfaceContext) -> bool:
    """`code_execution.code_mode`: programs call every tool of the conversation (off: main's seven)."""
    return parse_bool(availability.section(ctx, "code_execution").get("code_mode"))


def render_execute_code(fn: JsonObject, rctx: RenderContext) -> JsonObject:
    """A tool the session lacks (web off, say) must not appear, or the model keeps trying it."""
    text = fragments()["execute_code"]
    description = text[execution_mode(rctx.surface)]
    if code_mode(rctx.surface):
        start = description.index("Available via")
        end = description.index("{tool_lines}") + len("{tool_lines}\n\n")
        description = description[:start] + text["code_mode_tools"] + description[end:]
        lines = "\n".join(_program_lines(rctx.available, dict(text["doc_lines"])))
    else:
        lines = "\n".join(doc for name, doc in text["doc_lines"] if name in rctx.available)
    return {"name": "execute_code", "description": description.replace("{tool_lines}", lines),
            "parameters": text["parameters"]}


def _program_lines(available: frozenset[str], documented: Mapping[str, str]) -> list[str]:
    """One entry per listed tool a program may call, in name order: its generated signature and either main's
    note on what it returns (the seven tools main documented) or the first sentence of its description."""
    table = registry.load()
    lines = []
    for name in sorted(available - EXCLUDED):
        spec = table.get(name)
        if spec is None or spec.deferred or (stub := signatures.stub(name, spec.schema)) is None:
            continue
        returns = "\n".join(line.strip() for line in documented[name].splitlines()[1:]) if name in documented else None
        lines.append(signatures.line(stub, returns=returns, parallel=spec.parallel_safe))
    return lines


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("execute_code", "code_execution", s["execute_code"],
                 handler="hermes.tools.exec.code.handler:execute_code",
                 guard="hermes.tools.exec.code.handler:guard", available=sandbox_available,
                 render=render_execute_code, max_result_chars=100_000),
    )
