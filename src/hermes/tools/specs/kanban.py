"""Worker tools belong to the assigned session. Board routing belongs to an opted-in orchestrator."""

from collections.abc import Mapping

from hermes.core.json import JsonObject
from hermes.tools.registry.types import SurfaceContext, ToolSpec


def orchestrator(ctx: SurfaceContext) -> bool:
    if ctx.environ.get("HERMES_DELEGATED_CHILD_CONTEXT"):
        return False
    if ctx.environ.get("HERMES_KANBAN_TASK") and not ctx.environ.get("HERMES_CRON_SESSION"):
        return False
    legacy = ctx.config.get("toolsets")
    if isinstance(legacy, list | tuple) and "kanban" in legacy:
        return True
    if ctx.enabled_toolsets is not None:
        return "kanban" in ctx.enabled_toolsets
    key = "cli" if ctx.platform in ("desktop", "tui") else ctx.platform
    saved = ctx.config.get("platform_toolsets")
    names = saved.get(key) if isinstance(saved, dict) else None
    return isinstance(names, list) and "kanban" in names


def available(ctx: SurfaceContext) -> bool:
    if ctx.environ.get("HERMES_DELEGATED_CHILD_CONTEXT"):
        return False
    if ctx.environ.get("HERMES_KANBAN_TASK") and not ctx.environ.get("HERMES_CRON_SESSION"):
        return True
    return orchestrator(ctx)


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return tuple(
        ToolSpec(
            name,
            "kanban",
            schema,
            handler=f"hermes.tools.kanban:{name}",
            available=orchestrator if name in {"kanban_list", "kanban_unblock"} else available,
        )
        for name, schema in s.items()
    )
