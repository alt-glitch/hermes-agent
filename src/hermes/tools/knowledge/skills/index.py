"""The ``## Skills`` block of the system prompt, rendered from the catalog.

Rows are the catalog's loadable skills (what skill_view resolves), filtered by the offer-time
gates, the session's tools and toolsets, the session platform and the disabled set. The coding
posture's `focus` mode (categories demoted to names only) is not in this build, so no category is
ever demoted; plugin-registered skills are not either. The parsed records come through the home's
`.skills_prompt_snapshot.json` (`snapshot`): a session open re-parses only the SKILL.md files that
changed since the last one.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.tools.knowledge.skills.catalog import TIER_LOCAL, TIER_PROJECT, SkillEntry, load_catalog
from hermes.tools.knowledge.skills.settings import SkillSettings, clip_description
from hermes.tools.knowledge.skills.snapshot import SNAPSHOT_NAME, RecordCache

if TYPE_CHECKING:
    from hermes.core.config.store import Config
    from hermes.core.home import Home
    from hermes.tools.knowledge.skills.plugin_skills import PluginSkill

ONESHOT_GUIDANCE = (
    "## Skills\n"
    "Scan the skills below and load one with skill_view(name) only when it carries domain knowledge you lack "
    "for THIS task (an API, a tool's commands, a project's conventions). Do not load general process skills "
    "(testing, debugging, review methodology) for work you already know how to do.\n"
)


def _interactive_guidance(basic_tools: str) -> str:
    return (
        "## Skills\n"
        "Before replying, scan the skills below. If a skill matches or is even partially relevant to your "
        "task, you MUST load it with skill_view(name) and follow its instructions. Err on the side of "
        "loading — it is always better to have context you don't need than to miss critical steps, pitfalls, "
        "or established workflows. Skills contain specialized knowledge — API endpoints, tool-specific "
        "commands, and proven workflows that outperform general-purpose approaches. Load the skill "
        f"even if you think you could handle the task with basic tools like {basic_tools}. "
        "Skills also encode the user's preferred approach, conventions, and quality standards for tasks like "
        "code review, planning, and testing — load them even for tasks you already know how to do, because "
        "the skill defines how it should be done here.\n"
        "If a skill has issues, fix it with skill_manage(action='patch').\n"
        "After difficult/iterative tasks, offer to save as a skill. If a skill you loaded was missing steps, "
        "had wrong commands, or needed pitfalls you discovered, update it before finishing.\n"
        "\n"
    )


def _shown(conditions: Mapping[str, tuple[str, ...]], tools: frozenset[str], toolsets: frozenset[str],
           platform: str) -> bool:
    """False if the skill's activation rules exclude it: ``session_platforms`` is the channel gate,
    ``fallback_for_*`` hides a skill whose primary is present, ``requires_*`` one whose need is absent."""
    wanted = [p.strip().lower() for p in conditions.get("session_platforms", ()) if p.strip()]
    if wanted and platform and platform.strip().lower() not in wanted:
        return False
    return not (
        any(ts in toolsets for ts in conditions.get("fallback_for_toolsets", ()))
        or any(t in tools for t in conditions.get("fallback_for_tools", ()))
        or any(ts not in toolsets for ts in conditions.get("requires_toolsets", ()))
        or any(t not in tools for t in conditions.get("requires_tools", ()))
    )


def _lines(by_category: dict[str, list[tuple[str, str]]]) -> list[str]:
    lines = []
    for category in sorted(by_category):
        rows: dict[str, str] = {}
        for name, desc in sorted(by_category[category], key=lambda x: x[0]):  # first entry per name wins
            rows.setdefault(name, desc)
        # A one-skill category is a single top-level row: its header would only repeat the row.
        indent = "  " if len(rows) == 1 else "    "
        if len(rows) > 1:
            lines.append(f"  {category}:")
        lines.extend(f"{indent}- {name}: {desc}" if desc else f"{indent}- {name}" for name, desc in rows.items())
    return lines


def _render(by_category: dict[str, list[tuple[str, str]]], tools: frozenset[str], unloadable: list[str],
            oneshot: bool) -> str:
    if not by_category:
        return ""
    note = (f"\n(A copy of {', '.join(unloadable)} is not listed: it shares both its name and its path "
            "with a different skill in the same skills directory tier (e.g. another external_dirs entry), "
            "so skill_view cannot load it — rename one.)") if unloadable else ""
    listing = "<available_skills>\n" + "\n".join(_lines(by_category)) + "\n</available_skills>"
    if oneshot:
        return ONESHOT_GUIDANCE + "\n" + listing + note
    basic = "terminal" if "web_search" not in tools else "web_search or terminal"
    return (_interactive_guidance(basic) + listing
            + "\n\nOnly proceed without loading a skill if genuinely none are relevant to the task." + note)


def visible_entries(settings: SkillSettings, *, platform: str, tool_names: frozenset[str],
                    toolsets: frozenset[str]) -> list[SkillEntry]:
    cache = RecordCache.open(settings.home / SNAPSHOT_NAME)
    catalog = load_catalog(settings, cache.read)
    cache.save()
    if not settings.local.exists() and all(r.tier == TIER_LOCAL for r in catalog.roots):
        return []
    disabled = settings.disabled_for(platform)
    return [e for e in catalog.entries
            if e.status != "shadowed" and not e.is_disabled(disabled) and e.offerable(settings)
            and _shown(e.record.conditions, tool_names, toolsets, platform)]


def render_index(home: Home, config: Config, environ: Mapping[str, str], *, cwd: Path, platform: str,
                 tool_names: frozenset[str], toolsets: frozenset[str], oneshot: bool,
                 plugin_skills: tuple[PluginSkill, ...] = ()) -> str:
    """The whole skills block, or "" when nothing is listed. *cwd* would select trusted project
    skills, which this build does not offer (they need the skills_guard scanner). *plugin_skills* join
    under "plugin" through the same activation conditions (`main`'s `_plugin_skill_prompt_rows`)."""
    settings = SkillSettings.parse(home, config, environ)
    visible = visible_entries(settings, platform=platform, tool_names=tool_names, toolsets=toolsets)
    by_category: dict[str, list[tuple[str, str]]] = {}
    for entry in visible:
        if entry.load_name:
            desc = clip_description(entry.record.index_description(), settings.desc_limit)
            if entry.root.tier == TIER_PROJECT:
                desc = f"[project] {desc}".strip()
            by_category.setdefault(entry.index_category, []).append((entry.load_name, desc))
    if plugin_skills:
        from hermes.tools.knowledge.skills.plugin_skills import CATEGORY, index_rows

        listed = {name for rows in by_category.values() for name, _ in rows}
        for name, desc, record in index_rows(plugin_skills, settings, platform):
            if name not in listed and _shown(record.conditions, tool_names, toolsets, platform):
                listed.add(name)
                by_category.setdefault(CATEGORY, []).append((name, desc))
    unloadable = sorted({e.name for e in visible if not e.load_name})
    return _render(by_category, tool_names, unloadable, oneshot)
