"""`build(inputs) -> PromptSnapshot`: the section order and the rules that include each section.

Order (three cache tiers, joined by blank lines):
stable = identity, docs paragraph, guidance, alibaba identity, coding brief, then (no workspace
snapshot) operator instructions + toolchain line + platform hint; context = caller message,
project context files, then (workspace snapshot) the snapshot + operator instructions +
toolchain line + platform hint; volatile = skills index, memory, profile line, timestamp block,
runtime environment block. Worktree-dependent text follows project context so a shared
AGENTS.md stays inside the longest common prefix across worktrees.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent.prompt import coding as coding
from hermes.agent.prompt import context_files as context_files
from hermes.agent.prompt import environment
from hermes.agent.prompt import guidance as guidance
from hermes.agent.prompt import identity as identity
from hermes.agent.prompt import memory as memory
from hermes.agent.prompt import tail as tail
from hermes.agent.prompt import texts as texts
from hermes.agent.prompt.facts import Facts
from hermes.agent.prompt.types import ContextFile, PromptInputs, PromptSection, PromptSnapshot
from hermes.core.clock import Instant

if TYPE_CHECKING:
    from hermes.tools.knowledge.skills.index import SkillIndex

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
    load_soul: bool = False            # SOUL.md even when context files are skipped (`main`'s load_soul_identity)
    skip_memory: bool = False
    system_message: str | None = None
    toolchain: str | None = None      # a precomputed `environment.toolchain_line(environ)`
    memory_provider: str = ""          # an external memory provider's block, after the built-in memory
    plugin_sections: tuple[tuple[str, str], ...] = ()   # (name, text) from enabled plugins, after memory
    plugin_skills: tuple[tuple[str, Path], ...] = ()
    preloaded_skills: str = ""
    explain_files: bool = False
    bot_mode: str = ""                 # Bot Mode's teammate section: only in a profile's Bot Chat on a Bot Mode install


def build(inputs: PromptInputs, extras: Extras | None = None) -> PromptSnapshot:
    return build_with_index(inputs, extras)[0]


def build_with_index(inputs: PromptInputs, extras: Extras | None = None) -> tuple[PromptSnapshot, SkillIndex | None]:
    """Return the exact snapshot and the skill rows that contributed to it."""
    extras = extras or Extras()
    facts = Facts.of(inputs, extras.oneshot, extras.toolsets, extras.now, extras.context_length,
                     extras.pass_session_id, extras.skip_context_files, extras.skip_memory, load_soul=extras.load_soul)
    index = _skills_index(facts, extras)
    # Kept whenever asked: a chat that reads no project files still carries the home's SOUL.md, which /context names.
    files: list[ContextFile] | None = [] if extras.explain_files else None
    sections = _assemble(facts, extras, index.text if index else "", files)
    text = "\n\n".join(s.text for s in sections)
    return PromptSnapshot(text=text, sections=sections, meta=_meta(facts), files=tuple(files or ()),
                          skill_lines=index.entries if index and extras.explain_files else ()), index


def _assemble(facts: Facts, extras: Extras, skills: str, files: list[ContextFile] | None) -> tuple[PromptSection, ...]:
    project = "" if facts.skip_context_files else context_files.render(facts, files)
    soul = identity.soul(facts, files)
    posture = coding.posture(facts)
    after_workspace = [("operator_instructions", posture.trailing),
                       ("toolchain", environment.toolchain(facts, extras.toolchain)),
                       ("bot_mode", extras.bot_mode),
                       ("platform_hint", tail.platform_hint(facts))]
    stable = [("identity", soul or identity.DEFAULT),
              ("docs", identity.docs_paragraph(facts, skills)),
              *guidance.sections(facts),
              ("model_identity", identity.alibaba(facts)),
              ("coding_brief", posture.brief),
              ("preloaded_skills", extras.preloaded_skills)]
    context = [("system_message", extras.system_message or ""), ("project_context", project)]
    if posture.workspace:
        context += [("workspace", posture.workspace), *after_workspace]
    else:
        stable += after_workspace
    volatile = [("skills", skills), *memory.sections(facts), ("memory_provider", extras.memory_provider),
                *extras.plugin_sections,
                ("profile", tail.profile_line(facts)),
                ("session", tail.session_block(facts, timeless=bool(extras.bot_mode))),
                ("environment", environment.runtime_block(facts))]
    tiers = _said_once((("stable", stable), ("context", context), ("volatile", volatile)))
    return tuple(PromptSection(name, text.strip(), tier) for tier, rows in tiers for name, text in rows
                 if text and text.strip())


Tiers = tuple[tuple[str, list[tuple[str, str]]], ...]


def _said_once(tiers: Tiers) -> Tiers:
    """Each line of `texts.SAID_ELSEWHERE` left out of its section where the section that also says it is present."""
    present = {name for _, rows in tiers for name, text in rows if text and text.strip()}
    cuts = [(section, line) for section, line, by in texts.SAID_ELSEWHERE if by in present]
    return tuple((tier, [(name, _without(text, [line for section, line in cuts if section == name]))
                         for name, text in rows]) for tier, rows in tiers)


def _without(text: str, lines: list[str]) -> str:
    for line in lines:
        text = text.replace(line, "", 1)
    return text


def _skills_index(facts: Facts, extras: Extras) -> SkillIndex | None:
    if not any(name in facts.names for name in _SKILL_TOOLS):
        return None
    from hermes.tools.knowledge.skills.index import build_index  # catalog scan only when skills are on
    i = facts.inputs
    return build_index(i.home, i.config, i.environ, platform=i.platform, tool_names=facts.names,
                        toolsets=facts.toolsets, oneshot=facts.oneshot, cwd=i.cwd,
                        plugin_dirs=extras.plugin_skills)


def _meta(facts: Facts) -> dict[str, str]:
    i = facts.inputs
    return {"model": i.model, "provider": i.provider, "platform": i.platform, "cwd": str(i.cwd),
            "session_id": i.session_id or "", "profile": i.home.profile.name, "home": str(i.home.path),
            "started": i.started.isoformat(facts.zone), "timezone": facts.zone_name,
            "oneshot": "1" if facts.oneshot else "0"}
