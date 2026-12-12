"""Inspect a fresh prompt offline, using the same section and schema builders as a session."""

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent.prompt.build import Extras, build_with_index
from hermes.agent.prompt.types import PromptInputs
from hermes.cli.commands.config import effective
from hermes.core.clock import Instant
from hermes.core.config.store import Unreadable
from hermes.core.config.views import ModelSection
from hermes.tools import SurfaceContext, ToolSurface, build_surface

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.prompt_size import PromptSize
    from hermes.tools.knowledge.skills.index import SkillLine

_TIERS = (
    ("stable", "stable (identity/guidance/skills)"),
    ("context", "context (AGENTS.md/cwd files)"),
    ("volatile", "volatile (memory/profile/timestamp)"),
)


@dataclass(frozen=True, slots=True)
class Size:
    chars: int
    bytes: int


@dataclass(frozen=True, slots=True)
class Tools:
    count: int
    json_bytes: int


@dataclass(slots=True)
class Group:
    toolset: str
    tool_count: int = 0
    json_bytes: int = 0


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    index_line_bytes: int
    index_line_total_bytes: int
    index_line_shared_bytes: int
    index_line_skill_count: int
    skill_md_bytes: int | None
    path: str


@dataclass(frozen=True, slots=True)
class Report:
    platform: str
    model: str
    system_prompt: Size
    skills_index: Size
    memory: Size
    user_profile: Size
    tools: Tools
    sections: list[tuple[str, int, int]]
    skills_breakdown: list[Skill]
    toolsets_breakdown: list[Group]


def _size(text: str) -> Size:
    return Size(len(text), len(text.encode()))


def _skill(line: SkillLine) -> Skill:
    try:
        cost = line.path.stat().st_size
    except OSError:
        cost = None
    length = len(line.text.encode())
    return Skill(line.name, length, length, 0, 1, cost, str(line.path))


def _groups(surface: ToolSurface) -> list[Group]:
    groups: dict[str, Group] = {}
    for tool in surface.tools:
        name = surface.toolset_of(tool["function"]["name"]) or "(unknown)"
        group = groups.setdefault(name, Group(name))
        group.tool_count += 1
        group.json_bytes += len(json.dumps(tool, ensure_ascii=False).encode())
    return sorted(groups.values(), key=lambda g: (-g.json_bytes, g.toolset))


def measure(ctx: Context[PromptSize]) -> Report:
    env = effective.secrets(ctx)
    config = effective.config(ctx, "hermes prompt-size", env)
    platform = ctx.args.platform or "cli"
    model = config.view(ModelSection).default or ""
    tools = build_surface(SurfaceContext(platform, model, "", False, config, env, active_session=False))
    inputs = PromptInputs(home=ctx.home, cwd=Path.cwd(), scratch=ctx.home.path / "cache/scratch",
                          config=config, environ=env, model=model, provider="", platform=platform,
                          session_id=None, started=Instant(time.time()), tool_names=tools.names)
    prompt, index = build_with_index(inputs, Extras(oneshot=False, toolsets=tools.live_toolsets))
    blocks = {s.name: s.text for s in prompt.sections}
    sections = []
    for tier, label in _TIERS:
        size = _size(prompt.tier(tier))
        sections.append((label, size.chars, size.bytes))
    skills = [_skill(line) for line in index.entries] if index else []
    skills.sort(key=lambda row: (-(row.skill_md_bytes or 0), row.name))
    return Report(platform, model, _size(prompt.text), _size(index.listing if index else ""),
                  _size(blocks.get("memory", "")), _size(blocks.get("user", "")),
                  Tools(len(tools.tools), len(tools.wire.encode())), sections, skills, _groups(tools))


def _amount(n: int) -> str:
    return f"{n:>8,} B  ({n / 1024:.1f} KB)"


def render(report: Report) -> str:
    total, tools = report.system_prompt, report.tools
    lines = [
        f"Prompt-size breakdown (platform={report.platform}, model={report.model or 'unset'})", "",
        f"  System prompt total : {total.bytes:>8,} B  ({total.bytes / 1024:.1f} KB, {total.chars:,} chars)", "",
        "  Major blocks:",
        f"    {'skills index':<19}: {_amount(report.skills_index.bytes)}",
        f"    {'memory':<19}: {_amount(report.memory.bytes)}",
        f"    {'user profile':<19}: {_amount(report.user_profile.bytes)}", "",
        "  Prompt tiers:",
    ]
    lines.extend(f"    {label:<36}: {_amount(n)}" for label, _, n in report.sections)
    lines.extend(("", f"  Tool schemas         : {tools.json_bytes:>8,} B  "
                      f"({tools.json_bytes / 1024:.1f} KB, {tools.count} tools)"))
    if report.toolsets_breakdown:
        lines.extend(("", "  Toolsets by size (tool-schema JSON, largest first):",
                      f"    {'toolset':<22} {'tools':>5}  {'schema':>10}"))
        lines.extend(f"    {g.toolset:<22} {g.tool_count:>5}  {_amount(g.json_bytes)}"
                     for g in report.toolsets_breakdown)
    if skills := report.skills_breakdown:
        lines.extend(("", "  Skills by size (SKILL.md on-disk = read cost; index cost = attributed always-on bytes, "
                          "largest first):", f"    {'skill':<28} {'SKILL.md':>10}  {'index cost':>10}"))
        for skill in skills[:20]:
            name = skill.name if len(skill.name) <= 28 else skill.name[:27] + "…"
            size = f"{skill.skill_md_bytes:>8,} B" if skill.skill_md_bytes is not None else f"{'n/a':>10}"
            lines.append(f"    {name:<28} {size}  {skill.index_line_bytes:>8,} B")
        if len(skills) > 20:
            lines.append(f"    … and {len(skills) - 20} more (use --json for the full list)")
    return "\n".join(lines)


def main(ctx: Context[PromptSize]) -> int:
    try:
        report = measure(ctx)
    except (OSError, Unreadable) as error:
        print(f"Could not compute prompt-size breakdown: {error}")
        return 1
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2) if ctx.args.json else render(report))
    return 0
