"""`/context`: where a conversation's context window goes, as `main` estimates it
(`agent/context_breakdown.py:compute_session_context_breakdown`). The prompt is rendered again (as
`main` re-renders a live agent's tiers), each category priced with the same rough estimate the
compaction trigger uses; the window's occupancy is the provider's last reading plus an estimate of
the rows appended since, else the estimate. Rendering (labels, glyphs, the grid) is the host's.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from hermes.agent.compaction.policy import rough, rough_rows
from hermes.agent.prompt.size import Group, Skill, skill_sizes, toolset_sizes
from hermes.agent.prompt.types import ContextFile, PromptSnapshot

if TYPE_CHECKING:
    from hermes.store import StoredSession
    from hermes.tools import ToolSurface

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
    source: Literal["provider_usage", "provider_usage_plus_estimate", "local_estimate"]
    model: str
    files: tuple[ContextFile, ...] = ()
    toolsets: tuple[Group, ...] = ()
    skills: tuple[Skill, ...] = ()

    @property
    def estimated(self) -> bool:
        return self.source != "provider_usage"


@dataclass(frozen=True, slots=True)
class ContextOccupancy:
    """Provider reading plus any rows since it. Display only, independent of billed usage."""

    tokens: int
    estimated: bool


@dataclass(frozen=True, slots=True)
class Reading:
    """A provider's token count for a request and its reply, covering the first *rows* rows (the
    reply included); *anchor* is the uid of the last of them, to tell it still prices them."""

    tokens: int
    rows: int
    anchor: str


def breakdown(snapshot: PromptSnapshot, surface: ToolSurface, rows: Sequence[Mapping[str, Any]],
              uids: Sequence[str], readings: Sequence[Reading | None], window: int, model: str, *,
              expanded: bool = False) -> ContextBreakdown:
    """*readings* in order of preference (`main`: the turn's first reply, then the last one)."""
    memory = tuple(s.text for s in snapshot.sections if s.tier == "volatile" and s.name in _MEMORY_SECTIONS)
    tokens = categories(snapshot.tier("stable"), snapshot.tier("context"), snapshot.tier("volatile"), memory,
                        surface.tools, rows)
    current = occupancy(readings, rows, uids, window)
    # As `main`: skills are listed from the index in the stable tier; a prompt without one lists none.
    stable = snapshot.tier("stable")
    indexed = "<available_skills>" in stable and "</available_skills>" in stable
    return _report(tokens, current, window, model, files=snapshot.files,
                   toolsets=tuple(toolset_sizes(surface)) if expanded else (),
                   skills=tuple(skill_sizes(snapshot.skill_lines)) if expanded and indexed else ())


def stored(session: StoredSession, window: int) -> ContextBreakdown:
    """A status bar read uses only persisted inputs. Frozen prompts have no separate rules or memory tiers."""
    from hermes.agent.setup import wire

    sent, anchor = session.replay()
    rows = [wire(row) for row in sent]
    tokens = categories(session.system_prompt, "", "", (), _pinned_tools(session.tool_surface), rows)
    current = None
    if anchor:
        uids = [row.uid or "" for row in sent]
        reading = Reading(anchor.prompt + anchor.completion, anchor.rows, uids[anchor.rows - 1])
        current = occupancy([reading], rows, uids, window)
    return _report(tokens, current, window, session.model or "")


def _pinned_tools(document: str) -> list[Mapping[str, Any]]:
    """Old homes may have just tool names, no pin, or a damaged pin. Count only intact schemas."""
    if not document:
        return []
    try:
        pin = json.loads(document)
    except (ValueError, RecursionError):
        return []
    tools = pin.get("tools") if isinstance(pin, dict) else pin
    return [tool for tool in tools if isinstance(tool, dict)] if isinstance(tools, list) else []


def _report(tokens: Mapping[str, int], current: ContextOccupancy | None, window: int, model: str, *,
            files: tuple[ContextFile, ...] = (), toolsets: tuple[Group, ...] = (),
            skills: tuple[Skill, ...] = ()) -> ContextBreakdown:
    total = sum(tokens.values())
    used = current.tokens if current else min(total, window) if window else total
    source = "local_estimate" if current is None else (
        "provider_usage_plus_estimate" if current.estimated else "provider_usage")
    return ContextBreakdown(
        categories=tuple(ContextCategory(c, tokens[c]) for c in CATEGORIES if tokens[c] > 0 or c in _ALWAYS),
        estimated_total=total, context_max=window, context_used=used,
        context_percent=max(0, min(100, round(used / window * 100))) if window else 0, source=source, model=model,
        files=files, toolsets=toolsets, skills=skills)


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
            "memory": rough(_join(*memory)), "conversation": rough_rows(rows)}


def occupancy(readings: Sequence[Reading | None], rows: Sequence[Mapping[str, Any]], uids: Sequence[str],
              window: int) -> ContextOccupancy | None:
    """Use the first reading that still prices this transcript. Compaction can retire an anchor."""
    for reading in readings:
        if reading is None or reading.tokens <= 0 or not 0 < reading.rows <= len(rows):
            continue
        if uids[reading.rows - 1] != reading.anchor:
            continue
        tokens = reading.tokens
        after = len(rows) > reading.rows
        if after:
            tokens += rough_rows(rows, start=reading.rows)
        return ContextOccupancy(min(tokens, window) if window else tokens, estimated=after)
    return None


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
