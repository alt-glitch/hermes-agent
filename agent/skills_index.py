"""The ``## Skills`` block of the system prompt, rendered from the skill catalog.

The rows are the catalog's loadable skills (what skill_view resolves), filtered by the offer-time
gates, the session's tools and the disabled set, plus the skills enabled plugins registered. The
catalog does the parsing and its rows file makes a warm build one directory walk and one file read.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from agent.skill_catalog import current_catalog, forget_catalogs
from agent.skill_utils import (
    TIER_LOCAL, TIER_PROJECT, clip_skill_description, extract_skill_conditions, extract_skill_description,
    get_disabled_skill_names, get_skill_desc_limit, skill_offerable,
)

logger = logging.getLogger(__name__)


def clear_skills_system_prompt_cache(*, clear_snapshot: bool = False) -> None:
    """Drop the in-memory catalogs. Edits are seen without this (the catalog key carries every SKILL.md's
    stat stamp, and the rows file is checked row by row), so *clear_snapshot* keeps the rows file."""
    forget_catalogs()


def _skill_should_show(
    conditions: dict, available_tools: set[str] | None, available_toolsets: set[str] | None,
    session_platform: str | None = None,
) -> bool:
    """False if the skill's conditional activation rules exclude it."""
    # Gateway-channel gate runs regardless of tool info; fails open when the platform is unknown.
    wanted_platforms = [str(p).strip().lower() for p in (conditions.get("session_platforms") or []) if str(p).strip()]
    if wanted_platforms and session_platform and session_platform.strip().lower() not in wanted_platforms:
        return False
    if available_tools is None and available_toolsets is None:
        return True  # no filtering info — show everything
    at, ats = available_tools or set(), available_toolsets or set()
    # fallback_for: hide when the primary IS available; requires: hide when a requirement is NOT.
    return not (
        any(ts in ats for ts in conditions.get("fallback_for_toolsets", []))
        or any(t in at for t in conditions.get("fallback_for_tools", []))
        or any(ts not in ats for ts in conditions.get("requires_toolsets", []))
        or any(t not in at for t in conditions.get("requires_tools", []))
    )


def plugin_skill_disabled(qualified: str, disabled) -> bool:
    """A plugin skill is disabled by its qualified name or by its bare name."""
    return qualified in disabled or qualified.partition(":")[2] in disabled


def _plugin_skill_prompt_rows(
    disabled: set[str], available_tools: set[str] | None, available_toolsets: set[str] | None,
    session_platform: str | None,
) -> list[tuple[str, str]]:
    """``(qualified_name, description)`` for every skill registered by an ENABLED plugin
    (``ctx.register_skill``), filtered through the same offer-time gates as on-disk skills. Plugin
    skills live in the plugin manager's registry, never under a skills root; the qualified name is
    what skill_view resolves, and unloading a plugin removes its entries."""
    rows: list[tuple[str, str]] = []
    try:
        from hermes_cli.plugins import discover_plugins, get_plugin_manager
        discover_plugins()  # idempotent; joins an in-flight discovery (same call skills_list makes)
        for meta in get_plugin_manager().list_plugin_skill_metadata():
            name = str(meta.get("name") or "")
            if not name or plugin_skill_disabled(name, disabled):
                continue
            frontmatter = meta.get("frontmatter") or {}
            if not skill_offerable(frontmatter) or not _skill_should_show(
                    extract_skill_conditions(frontmatter), available_tools, available_toolsets, session_platform):
                continue
            desc = clip_skill_description(str(meta.get("description") or "").strip()) or extract_skill_description(frontmatter)
            rows.append((name, desc))
    except Exception:
        logger.debug("Plugin skill prompt rows unavailable", exc_info=True)
    return rows


def _current_session_platform_hint() -> str:
    """Active platform without importing the gateway package on CLI startup."""
    platform = os.environ.get("HERMES_PLATFORM") or os.environ.get("HERMES_SESSION_PLATFORM")
    if platform:
        return platform
    get_session_env = getattr(sys.modules.get("gateway.session_context"), "get_session_env", None)
    try:
        return (get_session_env("HERMES_SESSION_PLATFORM") if get_session_env else "") or ""
    except Exception:
        return ""


def build_skills_system_prompt(
    available_tools: set[str] | None = None, available_toolsets: set[str] | None = None,
    compact_categories: frozenset[str] | None = None, skills_dir_override: Path | None = None,
) -> str:
    """Compact skill index for the system prompt.

    Rows are the names skill_view resolves (a same-tier duplicate under its exact relative path).
    ``compact_categories`` (coding posture) demotes categories to a names-only line; nothing is hidden.
    ``skills_dir_override`` makes the home explicit: a build thread that never bound the HERMES_HOME
    ContextVar would otherwise list the default profile's skills in a bot's prompt.
    """
    from agent.safe_worker_policy import safe_worker_enabled
    from hermes_constants import get_skills_dir, reset_hermes_home_override, set_hermes_home_override
    from tools.context import host_feature_enabled

    if safe_worker_enabled() or not host_feature_enabled("skills"):
        return ""
    skills_dir = Path(skills_dir_override) if skills_dir_override is not None else get_skills_dir()
    home_token = set_hermes_home_override(str(skills_dir.parent)) if skills_dir_override is not None else None
    try:
        catalog = current_catalog(skills_dir)
        if not skills_dir.exists() and all(root.tier == TIER_LOCAL for root in catalog.roots):
            return ""
        platform = _current_session_platform_hint() or None
        disabled = get_disabled_skill_names(platform)
        limit = get_skill_desc_limit()
        visible = [e for e in catalog.entries
                   if e.status != "shadowed" and not e.is_disabled(disabled) and e.record.offerable()
                   and _skill_should_show(e.record.conditions, available_tools, available_toolsets, platform)]
        by_category: dict[str, list[tuple[str, str]]] = {}
        for entry in visible:
            if not entry.load_name:
                continue
            desc = clip_skill_description(entry.record.index_description(), limit)
            if entry.root.tier == TIER_PROJECT:
                desc = f"[project] {desc}".strip()
            by_category.setdefault(entry.index_category, []).append((entry.load_name, desc))
        listed = {name for rows in by_category.values() for name, _ in rows}
        for name, desc in _plugin_skill_prompt_rows(disabled, available_tools, available_toolsets, platform):
            if name not in listed:
                listed.add(name)
                by_category.setdefault("plugin", []).append((name, desc))
        unloadable = sorted({e.name for e in visible if not e.load_name})
        return _render_skills_index(by_category, compact_categories, available_tools, unloadable)
    finally:
        if home_token is not None:
            reset_hermes_home_override(home_token)


def _render_skills_index(
    skills_by_category: dict[str, list[tuple[str, str]]],
    compact_categories: frozenset[str] | None, available_tools: set[str] | None,
    unloadable: tuple[str, ...] | list[str] = (),
) -> str:
    """Render the ## Skills block; "" when there is nothing to list. *unloadable* names (different skills
    sharing a name AND relative path within one tier) get a rename note instead of a row skill_view would refuse."""
    if not skills_by_category:
        return ""
    # Demoted categories collapse to one names-only line, never dropped: agent-created skills are the
    # model's project memory and it won't rediscover them via skills_list. Nested categories follow their parent.
    demoted = frozenset(cat for cat in skills_by_category if cat.split("/", 1)[0] in (compact_categories or frozenset()))
    hidden_note = (
        "\n(Categories marked [names only] are outside the current coding "
        "context, so their descriptions are omitted — the skills work "
        "normally and load with skill_view(name) as usual.)"
    ) if demoted else ""
    if unloadable:
        hidden_note += (f"\n(A copy of {', '.join(unloadable)} is not listed: it shares both its name and its path "
                        "with a different skill in the same skills directory tier (e.g. another external_dirs entry), "
                        "so skill_view cannot load it — rename one.)")
    # Don't name web_search when the session has no web tools (dangling reference).
    _basic_tools = "terminal" if available_tools is not None and "web_search" not in available_tools else "web_search or terminal"
    index_lines = []
    for category in sorted(skills_by_category):
        entries = skills_by_category[category]
        if category in demoted:
            index_lines.append(f"  {category} [names only]: {', '.join(sorted({n for n, _ in entries}))}")
            continue
        rows: dict[str, str] = {}
        for name, desc in sorted(entries, key=lambda x: x[0]):  # stable: first entry per name wins
            rows.setdefault(name, desc)
        # A one-skill category is a single top-level row: its header would only repeat the row.
        indent = "  " if len(rows) == 1 else "    "
        if len(rows) > 1:
            index_lines.append(f"  {category}:")
        index_lines.extend(f"{indent}- {name}: {desc}" if desc else f"{indent}- {name}" for name, desc in rows.items())
    from agent.oneshot_footprint import ONESHOT_SKILLS_LOAD_GUIDANCE, is_single_query_session
    if is_single_query_session():
        return (
            ONESHOT_SKILLS_LOAD_GUIDANCE
            + "\n<available_skills>\n" + "\n".join(index_lines) + "\n</available_skills>"
            + hidden_note
        )
    return (
        "## Skills\n"
        "Before replying, scan the skills below. If a skill matches or is even partially relevant to your "
        "task, you MUST load it with skill_view(name) and follow its instructions. Err on the side of "
        "loading — it is always better to have context you don't need than to miss critical steps, pitfalls, "
        "or established workflows. Skills contain specialized knowledge — API endpoints, tool-specific "
        "commands, and proven workflows that outperform general-purpose approaches. Load the skill "
        f"even if you think you could handle the task with basic tools like {_basic_tools}. "
        "Skills also encode the user's preferred approach, conventions, and quality standards for tasks like "
        "code review, planning, and testing — load them even for tasks you already know how to do, because "
        "the skill defines how it should be done here.\n"
        "If a skill has issues, fix it with skill_manage(action='patch').\n"
        "After difficult/iterative tasks, offer to save as a skill. If a skill you loaded was missing steps, "
        "had wrong commands, or needed pitfalls you discovered, update it before finishing.\n"
        "\n"
        "<available_skills>\n"
        + "\n".join(index_lines) + "\n"
        "</available_skills>\n\n"
        "Only proceed without loading a skill if genuinely none are relevant to the task."
        + hidden_note
    )
