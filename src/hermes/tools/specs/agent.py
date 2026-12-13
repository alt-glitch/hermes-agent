"""clarify, cronjob_manage, delegate_task, memory, session_search, todo_list."""

import copy
import os
from collections.abc import Mapping
from typing import Any

from hermes.core.json import JsonObject
from hermes.core.scalars import parse_bool
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, availability, fragments

_M = "hermes.tools.specs.agent"
_SESSION_FLAGS = ("HERMES_INTERACTIVE", "HERMES_GATEWAY_SESSION", "HERMES_EXEC_ASK", "HERMES_CRON_SESSION")
_LIVE_CONTROL = frozenset({"action", "subagent_id", "message"})


def cronjob_available(ctx: SurfaceContext) -> bool:
    """An attended or scheduled session. ACP and offline inspections need an explicit session marker."""
    attended = ctx.active_session and ctx.platform != "acp"
    return attended or any(availability.flag(ctx, name) for name in _SESSION_FLAGS)


def render_cronjob_manage(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """The `script` hint names the active profile's home: one process serves many profiles."""
    params = copy.deepcopy(fn["parameters"])
    params["properties"]["script"]["description"] = fragments()["cronjob_script"].replace(
        "{home}", availability.display_home(rctx.surface))
    return {**fn, "parameters": params}


def _memory_flags(ctx: SurfaceContext) -> tuple[bool, bool]:
    memory = availability.section(ctx, "memory")
    return (parse_bool(memory.get("memory_enabled"), True), parse_bool(memory.get("user_profile_enabled"), True))


def memory_available(ctx: SurfaceContext) -> bool:
    return any(_memory_flags(ctx))


def render_memory(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Advertise only the enabled stores as targets."""
    targets = [t for t, on in zip(("memory", "user"), _memory_flags(rctx.surface), strict=True) if on]
    params = copy.deepcopy(fn["parameters"])
    target, description = params["properties"]["target"], fn["description"]
    target["enum"] = targets
    if len(targets) == 1:
        text = fragments()
        target["description"], replacement = text["memory_single_target"][targets[0]]
        description = description.replace(text["memory_targets_sentence"], replacement)
    return {**fn, "description": description, "parameters": params}


def session_search_available(ctx: SurfaceContext) -> bool:
    """Needs the profile home the state database lives in."""
    return os.path.exists(availability.home_path(ctx))


def _delegation(ctx: SurfaceContext) -> dict[str, Any]:
    return availability.section(ctx, "delegation")


def _int_knob(config: dict[str, Any], key: str, default: int) -> int:
    try:
        return max(1, int(config[key])) if config.get(key) is not None else default
    except (TypeError, ValueError):
        return default


def _description(ctx: SurfaceContext, independent: bool) -> str:
    """Only guidance stated nowhere else in the schema; recursion is mentioned only where available."""
    config, text = _delegation(ctx), fragments()["delegate_task"]
    depth = _int_knob(config, "max_spawn_depth", 1)
    orchestrator = config.get("orchestrator_enabled", True)
    if isinstance(orchestrator, str):
        orchestrator = orchestrator.strip().lower() in {"true", "1", "yes", "on"}
    elif not isinstance(orchestrator, bool):
        orchestrator = True
    if depth >= 2 and orchestrator:
        restrictions = text["restrictions_deep"].replace("{depth}", str(depth))
    else:
        restrictions = text["restrictions_flat"]
    if ctx.oneshot:  # children are joined inside the call: the background paragraph never applies
        delivery = text["oneshot_delivery"]
    else:
        delivery = text["delivery"].replace("{delivery}", text["independent" if independent else "joined"])
    return text["head"].replace("{delivery_paragraph}", delivery) + restrictions + text["tail"]


def _tasks_schema(tasks: dict[str, Any], ctx: SurfaceContext, independent: bool) -> dict[str, Any]:
    tasks = {**tasks, "maxItems": _int_knob(_delegation(ctx), "max_concurrent_children", 10)}
    items = tasks["items"]
    if independent and not ctx.oneshot:
        tasks["items"] = {**items, "required": ["goal", "group"]}
    else:  # `group` only changes background delivery
        props = {k: v for k, v in items["properties"].items() if k != "group"}
        tasks["items"] = {**items, "properties": props, "required": [k for k in items["required"] if k != "group"]}
    return tasks


def _restrict_children_line(desc: str, available: frozenset[str]) -> str:
    """Name only sibling tools the session has (or drop the line when none apply)."""
    blocked = [t for t in ("clarify", "memory", "cronjob_manage") if t in available]
    if len(blocked) == 3:
        return desc
    phrasings = (("delegate_task, clarify, memory, or cronjob", True), ("clarify, memory, or cronjob", False))
    found = next((phrasing for phrasing in phrasings if phrasing[0] in desc), None)
    if found is None:
        return desc
    full, self_named = found
    if not blocked:
        start = desc.find("- Children cannot call " + full)
        return desc if start == -1 else desc[:start] + desc[desc.index("\n", start) + 1:]
    names = (["delegate_task"] if self_named else []) + blocked
    replacement = " or ".join(names) if len(names) <= 2 else ", ".join(names[:-1]) + ", or " + names[-1]
    return desc.replace(full, replacement)


def render_delegate_task(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Limits follow config. A one-shot session gets the joined variant: no live-control parameters
    (no running child to reach) and no background-delivery paragraph. The session's delegation backend
    (`delegation.backend`) adds its per-task fields and its description addendum."""
    ctx = rctx.surface
    independent = parse_bool(_delegation(ctx).get("independent_completions"), False)
    props = {k: dict(v) for k, v in fn["parameters"]["properties"].items()}
    props["tasks"] = _tasks_schema(props["tasks"], ctx, independent)
    if ctx.delegation.parameters:  # the session's delegation backend's own per-task fields
        items = props["tasks"]["items"]
        props["tasks"] = {**props["tasks"], "items": {**items, "properties": {
            **items["properties"], **{k: dict(v) for k, v in ctx.delegation.parameters.items()}}}}
    if ctx.oneshot:
        props = {k: v for k, v in props.items() if k not in _LIVE_CONTROL}
    desc = _restrict_children_line(_description(ctx, independent), rctx.available)
    if ctx.delegation.description:
        desc = f"{desc}\n{ctx.delegation.description}"
    return {**fn, "description": desc, "parameters": {**fn["parameters"], "properties": props}}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("clarify", "clarify", s["clarify"], handler="hermes.tools.questions.clarify:clarify"),
        ToolSpec("cronjob_manage", "cronjob", s["cronjob_manage"],
                 handler="hermes.tools.scheduling.tool.manage:cronjob_manage",
                 available=f"{_M}:cronjob_available",
                 render=f"{_M}:render_cronjob_manage"),
        ToolSpec("delegate_task", "delegation", s["delegate_task"], handler="hermes.tools.delegation:delegate_task",
                 render=f"{_M}:render_delegate_task"),
        ToolSpec("memory", "memory", s["memory"], handler="hermes.tools.knowledge.memory.handler:memory",
                 available=f"{_M}:memory_available", render=f"{_M}:render_memory"),
        ToolSpec("session_search", "session_search", s["session_search"],
                 handler="hermes.tools.knowledge.session_search.search:session_search",
                 available=f"{_M}:session_search_available",
                 parallel_safe=True),
        ToolSpec("todo_list", "todo", s["todo_list"], handler="hermes.tools.knowledge.todo.handler:todo_list"),
    )
