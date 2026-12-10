"""Tool specs: skills_list, skill_view, skill_manage. Schemas: ``skills.json``."""

from tools.spec import ToolSpec, merge_overrides, words


def handle_skills_list(args, **kw):
    from tools.skills_tool import skills_list

    return skills_list(category=args.get("category"), task_id=kw.get("task_id"))


def handle_skill_manage(args, **kw):
    from tools.skill_manager_tool import _skill_manage_from

    return _skill_manage_from(args, task_id=kw.get("task_id"), session_id=kw.get("session_id"))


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
            render=merge_overrides("tools.skill_manager_tool:_skill_manage_schema_overrides"),
            emoji="📝",
            compat_args=words(
                "absorbed_into action category content file_content file_path name new_string old_string replace_all"
            ),
        ),
    )
