"""`/context`: where a conversation's context window goes, as `main` estimates it
(`agent/context_breakdown.py:compute_session_context_breakdown`). The prompt is rendered again (as
`main` re-renders a live agent's tiers), each category priced with the same rough estimate the
compaction trigger uses; the window's occupancy is the provider's last reading plus an estimate of
the rows appended since, else the estimate. Rendering (labels, glyphs, the grid) is the host's.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.agent.compaction.policy import rough, rough_rows
from hermes.agent.prompt.context_files import ContextFile
from hermes.agent.prompt.types import PromptSnapshot

# Display order. A category at zero is left out (nothing configured), except the conversation:
# every session has one, so zero there is a measurement.
CATEGORIES = ("system_prompt", "tool_definitions", "rules", "skills", "mcp", "subagent_definitions", "memory",
              "conversation")
_ALWAYS = frozenset({"conversation"})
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
    context_files: tuple[ContextFile, ...] = ()   # the files the prompt considered (`main`'s "Context files")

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
    # As `main`: the skills index counts as its own category where the stable tier holds it (this build's
    # sits in the volatile tier, so it stays in the system prompt's count, as `main`'s cache-split prompt has it).
    skills = next((s.text for s in snapshot.sections if s.tier == "stable" and s.name == "skills"), "")
    tokens = categories(snapshot.tier("stable"), snapshot.tier("context"), snapshot.tier("volatile"), memory, tools,
                        rows, skills)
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
               rows: Sequence[Mapping[str, Any]], skills: str = "") -> dict[str, int]:
    """Each category's tokens from the prompt's three tiers, its memory blocks, tools[] and the rows.
    As `main`: the skills index (*skills*, the stable tier's) is taken out of the stable tier, the memory
    blocks out of the volatile one, and the context tier is the "rules"."""
    system = _join(_strip(stable, skills), _strip(volatile, *memory))
    builtin, mcp, subagent = _split(tools)
    return {"system_prompt": rough(system), "tool_definitions": _json(builtin), "rules": rough(context),
            "skills": rough(skills), "mcp": _json(mcp), "subagent_definitions": _json(subagent),
            "memory": rough(_join(*memory)), "conversation": rough_rows(rows)}


def _occupancy(reading: Reading, rows: Sequence[Mapping[str, Any]], uids: Sequence[str]) -> tuple[int, str] | None:
    """A reading while it still prices the rows (a compaction rewrote them otherwise): exact at its
    own position, plus the estimate of what followed."""
    if reading.tokens <= 0 or not 0 < reading.rows <= len(rows) or uids[reading.rows - 1] != reading.anchor:
        return None
    after = len(rows) > reading.rows
    return (reading.tokens + rough_rows(rows, start=reading.rows),
            "provider_usage_plus_estimate" if after else "provider_usage")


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
