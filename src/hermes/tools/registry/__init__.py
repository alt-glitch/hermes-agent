"""The built-in tool table, as data.

`load()` reads every family's spec rows and schema text (`specs/<family>.py`, `specs/<family>.json`);
no handler module is imported. `select(ctx)` answers which tool names a session's toolsets grant,
before availability; the toolsets themselves live in `hermes.tools.toolsets`.
"""

import dataclasses
import importlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import FAMILIES, family_schemas

if TYPE_CHECKING:
    from hermes.tools.toolsets import Selection

LEGACY_ALIASES: Mapping[str, str] = MappingProxyType({
    "todo": "todo_list", "cronjob": "cronjob_manage", "process": "process_manage"})


@dataclass(frozen=True, slots=True)
class ArgRules:
    """Argument names outside the schema's promise. `compat`: a call shape the schema does not describe
    that the handler owns (its presence suspends the missing-argument check). `self_checked`: required
    names the handler refuses itself, with a better message."""

    compat: frozenset[str] = frozenset()
    self_checked: frozenset[str] = frozenset()


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


ARG_RULES: Mapping[str, ArgRules] = MappingProxyType({
    "a2a_call": ArgRules(_words("agent_name name text task contextId")),
    "a2a_orchestrate": ArgRules(_words("task")),
    "a2a_history": ArgRules(_words("contextId")),
    "write_file": ArgRules(_words("cross_profile"), _words("content path")),
    "patch": ArgRules(_words("cross_profile mode patch")),
    "search_files": ArgRules(self_checked=_words("pattern")),
    "terminal": ArgRules(_words("code notify_on_complete watch_patterns")),
    "execute_code": ArgRules(_words("command"), _words("code")),
    "browser_exec": ArgRules(_words("local")),
    "vision_analyze": ArgRules(self_checked=_words("question")),
    "video_analyze": ArgRules(self_checked=_words("question")),
    "video_generate": ArgRules(_words(
        "operation video_url image_url reference_image_urls negative_prompt audio seed upscale")),
    "kanban_create": ArgRules(_words("session_id project_id")),
    "kanban_attach_url": ArgRules(_words("title")),
    "skill_manage": ArgRules(_words(
        "absorbed_into action category content file_content file_path name new_string old_string replace_all")),
    "cronjob_manage": ArgRules(_words(
        "attach_to_session catch_up context_from continuity deliver enabled_toolsets failure_deliver grace_minutes "
        "include_disabled job_id monitor_script monitor_url name no_agent paused_reason pinned prompt reason repeat "
        "schedule script skill skills timezone workdir wrap_response")),
    "delegate_task": ArgRules(_words("context goal images max_iterations output_schema role")),
    "memory": ArgRules(_words("action content new_text old_text"), _words("operations target")),
    "clarify": ArgRules(self_checked=_words("questions")),
    "image_generate": ArgRules(_words(
        "complexity creativity image_url intensity movement reference_image_urls resolution thinking upscale")),
    "text_to_speech": ArgRules(_words("find_voices voice_id")),
    "close_terminal": ArgRules(self_checked=_words("process_id")),
    "show_tip": ArgRules(self_checked=_words("selector text")),
    "react_to_message": ArgRules(self_checked=_words("emoji")),
})


def load() -> Mapping[str, ToolSpec]:
    """Every built-in spec by name, in family order."""
    table: dict[str, ToolSpec] = {}
    for family in FAMILIES:
        module = importlib.import_module(f"hermes.tools.specs.{family}")
        for spec in module.specs(family_schemas(family)):
            table[spec.name] = spec
    return MappingProxyType(table)


def select(ctx: SurfaceContext, table: Mapping[str, ToolSpec] | None = None) -> frozenset[str]:
    """The built-in tool names a session's toolsets grant, before availability (`toolsets.selection`).
    *table* is the spec table, whose rows say which toolset each tool registers into."""
    return selection(ctx, table if table is not None else load()).tools()


def selection(ctx: SurfaceContext, specs: Mapping[str, ToolSpec]) -> Selection:
    """Keep the session's named grants with the exact registry used to resolve them."""
    from hermes.tools import toolsets
    from hermes.tools.specs.availability import home_path

    grid = toolsets.Table.load(registered=[(spec.toolset, name) for name, spec in specs.items()])
    plugin = [spec for spec in ctx.plugin_specs if spec.name not in specs]
    if plugin:  # enabled plugins' toolsets follow main's plugin-toolset rule (`_platform.Selection.plugins`)
        keys: dict[str, list[str]] = {}
        for spec in plugin:
            keys.setdefault(spec.toolset, []).append(spec.name)
        ours = tuple(toolsets.PluginToolset(key, key, tuple(names)) for key, names in keys.items())
        grid = dataclasses.replace(grid, plugins=(*grid.plugins, *ours), registered=MappingProxyType(
            {**grid.registered, **{key: (*grid.registered.get(key, ()), *names) for key, names in keys.items()}}))
    facts = toolsets.Facts.read(Path(home_path(ctx)), ctx.environ)
    return toolsets.selection(grid, ctx.config.data, ctx.platform, facts, enabled=ctx.enabled_toolsets,
                              disabled=ctx.disabled_toolsets, oneshot=ctx.oneshot)

__all__ = [
    "ARG_RULES",
    "LEGACY_ALIASES",
    "ArgRules",
    "arguments",
    "deadline",
    "dispatch",
    "load",
    "select",
    "spillover",
    "strict_schema",
    "surface",
    "tool_search",
    "types",
]
