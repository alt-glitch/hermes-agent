"""`/context`: where a conversation's context window goes, as `main` estimates it
(`agent/context_breakdown.py:compute_session_context_breakdown`). The prompt is rendered again (as
`main` re-renders a live agent's tiers), each category priced with the same rough estimate the
compaction trigger uses; the window's occupancy is the provider's last reading plus an estimate of
the rows appended since, else the estimate. Rendering (labels, glyphs, the grid) is the host's.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.compaction._policy import rough, rough_rows
from hermes.agent.prompt.types import PromptSnapshot

# Display order. A category at zero is left out (nothing configured), except the conversation:
# every session has one, so zero there is a measurement.
CATEGORIES = ("system_prompt", "tool_definitions", "rules", "skills", "mcp", "subagent_definitions", "memory",
              "conversation")
_ALWAYS = frozenset({"conversation"})
_SKILLS = re.compile(r"<available_skills>.*?</available_skills>", re.DOTALL)
_SUBAGENT_TOOLS = frozenset({"delegate_task"})
_MEMORY_SECTIONS = ("memory", "user")


@dataclass(frozen=True, slots=True)
class ContextCategory:
    id: str                            # one of `CATEGORIES`
    tokens: int


@dataclass(frozen=True, slots=True)
class ContextBreakdown:
    categories: tuple[ContextCategory, ...]
    estimated_total: int               # the categories' sum
    context_max: int                   # the route's window
    context_used: int                  # occupancy, at most the window
    context_percent: int
    source: str                        # "provider_usage", "provider_usage_plus_estimate" or "local_estimate"
    model: str

    @property
    def estimated(self) -> bool:
        return self.source != "provider_usage"


@dataclass(frozen=True, slots=True)
class Reading:
    """A provider's token count for a request and its reply, covering the first *rows* rows (the
    reply included); *anchor* is the uid of the last of them, to tell it still prices them."""

    tokens: int
    rows: int
    anchor: str


def breakdown(snapshot: PromptSnapshot, tools: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]],
              uids: Sequence[str], readings: Sequence[Reading | None], window: int, model: str) -> ContextBreakdown:
    """*readings* in order of preference (`main`: the turn's first reply, then the last one)."""
    memory = tuple(s.text for s in snapshot.sections if s.tier == "volatile" and s.name in _MEMORY_SECTIONS)
    tokens = categories(snapshot.tier("stable"), snapshot.tier("context"), snapshot.tier("volatile"), memory, tools,
                        rows)
    total = sum(tokens.values())
    used, source = next((found for r in readings if r is not None and (found := _occupancy(r, rows, uids))),
                        (total, "local_estimate"))
    if window:
        used = min(used, window)
    return ContextBreakdown(
        categories=tuple(ContextCategory(c, tokens[c]) for c in CATEGORIES if tokens[c] > 0 or c in _ALWAYS),
        estimated_total=total, context_max=window, context_used=used,
        context_percent=max(0, min(100, round(used / window * 100))) if window else 0, source=source, model=model)


def categories(stable: str, context: str, volatile: str, memory: Sequence[str], tools: Sequence[Mapping[str, Any]],
               rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Each category's tokens from the prompt's three tiers, its memory blocks, tools[] and the rows.
    As `main`: the skills index is looked for in the stable tier, the memory blocks are taken out of
    the volatile one, and the context tier is the "rules"."""
    found = _SKILLS.search(stable)
    skills = found.group(0) if found else ""
    system = _join(_strip(stable, skills), _strip(volatile, *memory))
    builtin, mcp, subagent = _split(tools)
    return {"system_prompt": rough(system), "tool_definitions": _json(builtin), "rules": rough(context),
            "skills": rough(skills), "mcp": _json(mcp), "subagent_definitions": _json(subagent),
            "memory": rough(_join(*memory)), "conversation": rough_rows(main_rows(rows))}


def main_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The rows as `main` holds them in memory, which is what its estimate prices (each row's Python
    repr): a reply carries `reasoning` (unless `reasoning_content` does) and `finish_reason`, each of
    its calls a `call_id` and a Responses `response_item_id`, a tool result its tool's `name` and
    `tool_name`."""
    names: dict[str, str] = {}
    shaped: list[dict[str, Any]] = []
    for row in rows:
        row = dict(row)
        if row.get("role") == "assistant":
            calls = [dict(call) for call in row.get("tool_calls") or () if isinstance(call, Mapping)]
            content = row.get("reasoning_content")
            if not (isinstance(content, str) and content.strip()):
                row["reasoning"] = row.get("reasoning")
            row["finish_reason"] = "tool_calls" if calls else "stop"
            for call in calls:
                call_id = str(call.get("id") or "")
                call.update(call_id=call_id, response_item_id=_item_id(call_id))
                function = call.get("function")
                names[call_id] = str(function.get("name") or "") if isinstance(function, Mapping) else ""
            if calls:
                row["tool_calls"] = calls
        elif row.get("role") == "tool":
            name = names.get(str(row.get("tool_call_id") or ""), "")
            row.update(name=name, tool_name=name)
        shaped.append(row)
    return shaped


def _item_id(call_id: str) -> str:
    """`main`'s Responses function-call id for a call (`codex_responses_adapter._derive_responses_function_call_id`)."""
    sanitized = re.sub(r"[^A-Za-z0-9_-]", "", call_id)
    for candidate in (call_id, sanitized):
        if candidate.startswith("fc_") or (candidate.startswith("call_") and len(candidate) > len("call_")):
            return candidate if candidate.startswith("fc_") else f"fc_{candidate[len('call_'):]}"
    if sanitized:
        return f"fc_{sanitized[:48]}"
    return "fc_" + hashlib.sha1(call_id.encode("utf-8"), usedforsecurity=False).hexdigest()[:24]


def _occupancy(reading: Reading, rows: Sequence[Mapping[str, Any]], uids: Sequence[str]) -> tuple[int, str] | None:
    """A reading while it still prices the rows (a compaction rewrote them otherwise): exact at its
    own position, plus the estimate of what followed."""
    if reading.tokens <= 0 or not 0 < reading.rows <= len(rows) or uids[reading.rows - 1] != reading.anchor:
        return None
    after = main_rows(rows)[reading.rows:]  # shaped whole: a tool result is named by the call before it
    return reading.tokens + rough_rows(after), "provider_usage_plus_estimate" if after else "provider_usage"


def _split(tools: Sequence[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], ...]:
    builtin: list[Mapping[str, Any]] = []
    mcp: list[Mapping[str, Any]] = []
    subagent: list[Mapping[str, Any]] = []
    for tool in tools:
        function = tool.get("function")
        name = str((function if isinstance(function, Mapping) else tool).get("name") or "")
        (mcp if name.startswith("mcp_") else subagent if name in _SUBAGENT_TOOLS else builtin).append(tool)
    return builtin, mcp, subagent


def _json(value: Sequence[Mapping[str, Any]]) -> int:
    return rough(json.dumps(list(value), ensure_ascii=False)) if value else 0


def _strip(text: str, *blocks: str) -> str:
    for block in blocks:
        if block:
            text = text.replace(block, "")
    return text.strip()


def _join(*parts: str) -> str:
    return "\n\n".join(part for part in parts if part).strip()
