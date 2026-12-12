"""A2A is a bundled toolset. Only profiles opting into peers or serving A2A advertise the tools."""

from collections.abc import Mapping

from hermes.core.json import JsonObject
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import ToolSpec
from hermes.tools.specs.availability import Settings, env, section


def available(ctx: Settings) -> bool:
    return bool(section(ctx, "a2a_agents") or env(ctx, "A2A_PORT") or parse_bool(ctx.config.get("platforms.a2a.enabled")))


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return tuple(ToolSpec(name, "a2a", schema, handler=f"hermes.tools.a2a.handlers:{name}",
                          available="hermes.tools.specs.a2a:available") for name, schema in s.items())
