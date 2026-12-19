"""`/context all` lists a skill's cost only where the prompt carries the skills index (`main`'s
agent/context_breakdown.py `compute_context_details` reads it from the `<available_skills>` block of the stable
tier): a conversation whose prompt has no index (a chat built without it) lists none, as it prices none. Before, the
expanded listing showed every index line while the Skills category read 0 (slash, 2026-12-13 17:00)."""

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from hermes.agent.context_usage import breakdown
from hermes.agent.prompt.types import PromptSection, PromptSnapshot
from hermes.tools.knowledge.skills.index import SkillLine
from hermes.tools.registry.surface import ToolSurface

names = st.lists(st.from_regex(r"[a-z][a-z0-9-]{0,12}", fullmatch=True), min_size=1, max_size=5, unique=True)


def _snapshot(stable: str, lines: list[str]) -> PromptSnapshot:
    sections = (PromptSection("identity", "You are Hermes."), PromptSection("rest", stable))
    skills = tuple(SkillLine(name, Path(f"/skills/{name}/SKILL.md"), f"    - {name}: does {name}") for name in lines)
    return PromptSnapshot(text="\n\n".join(s.text for s in sections), sections=sections, meta={}, skill_lines=skills)


@given(lines=names, indexed=st.booleans())
def test_skills_are_listed_only_where_the_prompt_carries_their_index(lines: list[str], indexed: bool) -> None:
    block = "<available_skills>\n" + "\n".join(f"    - {n}: does {n}" for n in lines) + "\n</available_skills>"
    report = breakdown(_snapshot(block if indexed else "No skills here.", lines), ToolSurface(tools=()), [], [],
                       [], 128_000, "m", expanded=True)
    assert sorted(skill.name for skill in report.skills) == (sorted(lines) if indexed else [])
