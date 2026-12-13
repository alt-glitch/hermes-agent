"""skills_list, skill_view, skill_manage."""

from collections.abc import Mapping
from typing import Any

from hermes.core.json import JsonObject
from hermes.tools.registry.types import ToolSpec
from hermes.tools.specs import RenderContext, availability, fragments

_M = "hermes.tools.specs.skills"
_DESC_LIMIT, _DESC_LIMIT_MAX = 60, 1024


def _desc_limit(value: Any) -> int:
    """`skills.index_desc_limit` clamped to 60..1024; 60 when unset or not an integer."""
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError:
            return _DESC_LIMIT
    if not isinstance(value, int) or isinstance(value, bool):
        return _DESC_LIMIT
    return max(_DESC_LIMIT, min(value, _DESC_LIMIT_MAX))


def render_skill_manage(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """The description's char budget follows the profile's limit. The default width keeps the static
    bytes, so an unconfigured install's tools[] never changes."""
    limit = _desc_limit(availability.section(rctx.surface, "skills").get("index_desc_limit"))
    if limit == _DESC_LIMIT:
        return fn
    return {**fn, "description": fragments()["skill_manage"].replace("{limit}", str(limit))}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("skills_list", "skills", s["skills_list"], handler="hermes.tools.knowledge.skills.tools:skills_list",
                 parallel_safe=True),
        ToolSpec("skill_view", "skills", s["skill_view"], handler="hermes.tools.knowledge.skills.tools:skill_view",
                 parallel_safe=True),
        ToolSpec("skill_manage", "skills", s["skill_manage"], handler="hermes.tools.knowledge.skills.manage:skill_manage",
                 render=f"{_M}:render_skill_manage"),
    )
