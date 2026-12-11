"""Behavioral guidance blocks and the conditions that include them.

Universal blocks need any tool; the tool-aware paragraph needs the tool it names;
enforcement and execution discipline are model gates (`agent.tool_use_enforcement` /
`agent.execution_guidance`: "auto" matches the model lists, true/false force, a list gives
model-name substrings).
"""
from __future__ import annotations

from typing import Any

from hermes.agent.prompt import _memory as memory
from hermes.agent.prompt import _texts as texts
from hermes.agent.prompt.facts import Facts

_FORCING_WORDS = {**dict.fromkeys(("true", "always", "yes", "on"), True),
                  **dict.fromkeys(("false", "never", "no", "off"), False)}


def model_gate(setting: Any, model: str, default_models: tuple[str, ...]) -> bool:
    """A boolean or a yes/no word forces the gate; a list names model-name substrings (any
    case); anything else ("auto") matches *default_models*."""
    if isinstance(setting, bool):
        return setting
    if isinstance(setting, str) and (forced := _FORCING_WORDS.get(setting.lower())) is not None:
        return forced
    needles = [s.lower() for s in setting if isinstance(s, str)] if isinstance(setting, list) else default_models
    return any(needle in model.lower() for needle in needles)


def memory_guidance(facts: Facts) -> str:
    """Keeps the every-session scope of memory even when skills cannot be written."""
    memory_on, user_on = memory.enabled(facts)
    if not memory_on and not user_on:
        return ""
    frame = texts.MEMORY_FRAME if memory_on else texts.USER_PROFILE_FRAME
    routing = texts.SKILL_ROUTING if "skill_manage" in facts.names else texts.SKILL_ROUTING_NO_MANAGE
    return frame + routing + texts.MEMORY_RULES


def _kanban_owned(facts: Facts) -> bool:
    """Only the dispatcher-owned worker owns a task: delegate children inherit the env var."""
    env = facts.inputs.environ
    return bool((env.get("HERMES_KANBAN_TASK") or "").strip()) and not env.get("HERMES_DELEGATED_CHILD_CONTEXT")


def tool_paragraph(facts: Facts) -> str:
    names = facts.names
    parts = [memory_guidance(facts) if "memory" in names else "",
             texts.SESSION_SEARCH if "session_search" in names else "",
             texts.SKILLS_RECORD if "skill_manage" in names else "",
             texts.KANBAN if "kanban_show" in names and _kanban_owned(facts) else ""]
    return " ".join(p for p in parts if p)


def execution_discipline(names: frozenset[str]) -> str:
    text = texts.EXECUTION_DISCIPLINE
    for line, tools in texts.EXECUTION_LINE_TOOLS:
        if not tools & names:
            text = text.replace(line, "")
    return text


def sections(facts: Facts) -> list[tuple[str, str]]:
    """Steering lands only inside tool results; a one-shot has nobody to steer it and a cron
    agent is in no live-session map, so teaching them the marker only invites imitation."""
    names, model = facts.names, facts.inputs.model
    out: list[tuple[str, str]] = []
    if names:
        out += [("task_completion", texts.TASK_COMPLETION if facts.agent_flag("task_completion_guidance") else ""),
                ("parallel_calls", texts.PARALLEL_CALLS if facts.agent_flag("parallel_tool_call_guidance") else "")]
    out.append(("tool_guidance", tool_paragraph(facts)))
    if not names:
        return out
    if facts.inputs.platform != "cron" and not facts.oneshot:
        out.append(("notices", texts.NOTICE_NOTE))
    if model_gate(facts.agent("tool_use_enforcement", "auto"), model, texts.TOOL_USE_ENFORCEMENT_MODELS):
        out.append(("tool_use_enforcement", texts.TOOL_USE_ENFORCEMENT))
        if any(g in model.lower() for g in ("gemini", "gemma")):
            out.append(("google_operational", texts.GOOGLE_OPERATIONAL))
    if model_gate(facts.agent("execution_guidance", "auto"), model, texts.EXECUTION_GUIDANCE_MODELS):
        out.append(("execution_discipline", execution_discipline(names)))
    return out
