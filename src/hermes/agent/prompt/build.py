"""`build(inputs) -> PromptSnapshot`: the section order and the rules that include each section.

Order (three cache tiers, joined by blank lines):
stable = identity, docs paragraph, guidance, alibaba identity, coding brief, then (no workspace
snapshot) operator instructions + toolchain line + platform hint; context = caller message,
project context files, then (workspace snapshot) the snapshot + operator instructions +
toolchain line + platform hint; volatile = skills index, memory, profile line, timestamp block,
runtime environment block. Worktree-dependent text follows project context so a shared
AGENTS.md stays inside the longest common prefix across worktrees.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from hermes.agent.prompt import _coding as coding
from hermes.agent.prompt import _context_files as context_files
from hermes.agent.prompt import _guidance as guidance
from hermes.agent.prompt import _identity as identity
from hermes.agent.prompt import _memory as memory
from hermes.agent.prompt import _tail as tail
from hermes.agent.prompt import environment
from hermes.agent.prompt.facts import Facts
from hermes.agent.prompt.types import PromptInputs, PromptSection, PromptSnapshot
from hermes.core.clock import Instant

if TYPE_CHECKING:
    from hermes.tools.skills.plugin_skills import PluginSkill

_SKILL_TOOLS = ("skills_list", "skill_view", "skill_manage")


@dataclass(frozen=True, slots=True)
class Extras:
    """Inputs the prompt reads that `PromptInputs` does not carry yet.
    `oneshot=None` reads the `HERMES_SINGLE_QUERY_SESSION=1` marker a one-shot run sets;
    `toolsets=None` falls back to the tool names (right for the stock surface, where every
    toolset a bundled skill requires is named like its tool); `now=None` means `started`."""

    oneshot: bool | None = None
    toolsets: frozenset[str] | None = None
    now: Instant | None = None
    context_length: int | None = None
    pass_session_id: bool = False
    skip_context_files: bool = False
    skip_memory: bool = False
    system_message: str | None = None
    toolchain: str | None = None      # a precomputed `environment.toolchain_line(environ)`
    memory_provider: str = ""          # an external memory provider's block, after the built-in memory
    plugin_sections: tuple[tuple[str, str], ...] = ()   # (name, text) from enabled plugins, after memory
    plugin_skills: tuple[PluginSkill, ...] = ()          # enabled plugins' skills, in the skills index


def build(inputs: PromptInputs, extras: Extras | None = None) -> PromptSnapshot:
    extras = extras or Extras()
    facts = Facts.of(inputs, extras.oneshot, extras.toolsets, extras.now, extras.context_length,
                     extras.pass_session_id, extras.skip_context_files, extras.skip_memory)
    sections = _assemble(facts, extras)
    text = "\n\n".join(s.text for s in sections)
    return PromptSnapshot(text=text, sections=sections, meta=_meta(facts))


def _assemble(facts: Facts, extras: Extras) -> tuple[PromptSection, ...]:
    soul = identity.soul(facts)
    skills = _skills_index(facts, extras.plugin_skills)
    posture = coding.posture(facts)
    after_workspace = [("operator_instructions", posture.trailing),
                       ("toolchain", environment.toolchain(facts, extras.toolchain)),
                       ("platform_hint", tail.platform_hint(facts))]
    stable = [("identity", soul or identity.DEFAULT),
              ("docs", identity.docs_paragraph(facts, skills)),
              *guidance.sections(facts),
              ("model_identity", identity.alibaba(facts)),
              ("coding_brief", posture.brief)]
    context = [("system_message", extras.system_message or ""),
               ("project_context", "" if facts.skip_context_files else context_files.render(facts))]
    if posture.workspace:
        context += [("workspace", posture.workspace), *after_workspace]
    else:
        stable += after_workspace
    volatile = [("skills", skills), *memory.sections(facts), ("memory_provider", extras.memory_provider),
                *extras.plugin_sections,
                ("profile", tail.profile_line(facts)),
                ("session", tail.session_block(facts)),
                ("environment", environment.runtime_block(facts))]
    tiers = (("stable", stable), ("context", context), ("volatile", volatile))
    return tuple(PromptSection(name, text.strip(), tier) for tier, rows in tiers for name, text in rows
                 if text and text.strip())


def _skills_index(facts: Facts, plugin_skills: tuple[PluginSkill, ...] = ()) -> str:
    if not any(name in facts.names for name in _SKILL_TOOLS):
        return ""
    from hermes.tools.skills.index import render_index  # catalog scan only when skills are on
    i = facts.inputs
    return render_index(i.home, i.config, i.environ, cwd=i.cwd, platform=i.platform, tool_names=facts.names,
                        toolsets=facts.toolsets, oneshot=facts.oneshot, plugin_skills=plugin_skills)


def _meta(facts: Facts) -> dict[str, str]:
    i = facts.inputs
    return {"model": i.model, "provider": i.provider, "platform": i.platform, "cwd": str(i.cwd),
            "session_id": i.session_id or "", "profile": i.home.profile.name, "home": str(i.home.path),
            "started": i.started.isoformat(facts.zone), "timezone": facts.zone_name,
            "oneshot": "1" if facts.oneshot else "0"}
