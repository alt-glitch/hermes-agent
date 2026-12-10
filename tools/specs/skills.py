"""Tool specs: skills_list, skill_view, skill_manage. Schemas: ``skills.json``."""

from tools.spec import ToolSpec, merge_overrides, words


def handle_skills_list(args, **kw):
    from tools.skills_tool import skills_list

    return skills_list(category=args.get("category"), task_id=kw.get("task_id"))


def handle_skill_manage(args, **kw):
    from tools.skill_manager_tool import _skill_manage_from

    return _skill_manage_from(args, task_id=kw.get("task_id"), session_id=kw.get("session_id"))


def _skill_manage_description(desc_limit: int) -> str:
    return (
        "Create, update or delete skills: your procedural memory for recurring "
        "tasks. The operations apply atomically — any failure rolls "
        "every touched skill back. Ops: create (lands in "
        "the profile's skills directory or configured skills.create_dir; must precede that skill's other "
        "ops), patch (targeted old_string/new_string fix — preferred), "
        "write_file/remove_file (supporting files), delete (sole "
        "op only). Existing skills are modified wherever they live. "
        f"Description: max {desc_limit} chars, 'Use when <trigger>. <behavior>.', never "
        "the category name (the index shows it). Write lessons, not logs: "
        "imperative rule + why, no PR numbers/dates/incident narration, one "
        "rule per lesson, references/ named by topic (extend before adding). "
        "skill_view() shows format conventions."
    )


def _skill_manage_schema_overrides() -> dict | None:
    """The description's char budget follows the active profile's skills.index_desc_limit. The default
    width keeps the static schema bytes, so an unconfigured install's tools[] never changes."""
    from agent.skill_utils import SKILL_PROMPT_DESC_LIMIT, get_skill_desc_limit

    limit = get_skill_desc_limit()
    return None if limit == SKILL_PROMPT_DESC_LIMIT else {"description": _skill_manage_description(limit)}


def specs(s):
    return (
        ToolSpec(
            name="skills_list",
            toolset="skills",
            schema=s["skills_list"],
            handler="tools.specs.skills:handle_skills_list",
            emoji="📚",
        ),
        ToolSpec(
            name="skill_view",
            toolset="skills",
            schema=s["skill_view"],
            handler="tools.skills_tool:_skill_view_with_bump",
            emoji="📚",
        ),
        ToolSpec(
            name="skill_manage",
            toolset="skills",
            schema=s["skill_manage"],
            handler="tools.specs.skills:handle_skill_manage",
            render=merge_overrides("tools.specs.skills:_skill_manage_schema_overrides"),
            emoji="📝",
            compat_args=words(
                "absorbed_into action category content file_content file_path name new_string old_string replace_all"
            ),
        ),
    )
