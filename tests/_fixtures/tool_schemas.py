"""A built-in tool's function definition as the model is served it.

``served(name)`` is the static definition (``tools/specs/<family>.json`` plus its name);
``rendered(name)`` runs the tool's per-session render against every registered tool, the
way a surface build does.
"""

from tools.registry import registry
from tools.spec import RenderCtx


def served(name: str) -> dict:
    spec = registry.builtin[name]
    return {**spec.schema, "name": name}


def rendered(name: str) -> dict:
    spec = registry.builtin[name]
    definition = spec.definition(RenderCtx(frozenset(registry.get_all_tool_names())))
    assert definition is not None, f"{name} render dropped the tool"
    return definition["function"]
