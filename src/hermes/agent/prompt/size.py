"""Byte costs of the tool schemas and skill index shown by prompt-size and /context all."""

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.tools import ToolSurface
    from hermes.tools.knowledge.skills.index import SkillLine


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


def _skill(line: SkillLine) -> Skill:
    try:
        cost = line.path.stat().st_size
    except OSError:
        cost = None
    length = len(line.text.encode())
    return Skill(line.name, length, length, 0, 1, cost, str(line.path))


def skill_sizes(entries: tuple[SkillLine, ...]) -> list[Skill]:
    return sorted(map(_skill, entries), key=lambda row: (-(row.skill_md_bytes or 0), row.name))


def toolset_sizes(surface: ToolSurface) -> list[Group]:
    groups: dict[str, Group] = {}
    for tool in surface.tools:
        name = surface.toolset_of(tool["function"]["name"]) or "(unknown)"
        group = groups.setdefault(name, Group(name))
        group.tool_count += 1
        group.json_bytes += len(json.dumps(tool, ensure_ascii=False).encode())
    return sorted(groups.values(), key=lambda g: (-g.json_bytes, g.toolset))
