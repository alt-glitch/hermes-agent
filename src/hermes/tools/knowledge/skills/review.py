"""Autonomous skill changes require their own reads and reversible, verified consolidations."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.tools.knowledge.skills import (
    ESSENTIAL_SKILLS,
    SkillEntry,
    curator_jobs,
    curator_library,
    edits,
    hub,
    load_catalog,
    records,
)
from hermes.tools.knowledge.skills.hub_sources import contained
from hermes.tools.knowledge.skills.writes import document
from hermes.tools.registry.types import ToolContext
from hermes.tools.scheduling import jobs


def _folder(skills: edits.Skills, path: Path) -> Path:
    root = next((root for root in skills.roots() if path.is_relative_to(root)), None)
    if not root:
        raise ValueError("The skill is outside the active roots.")
    return contained(root, path.relative_to(root).as_posix())


def _locked(rows: Mapping[str, Any], names: set[str]) -> None:
    for name in names:
        row = rows.get(name, {})
        if not isinstance(row, dict) or row.get("locked"):
            raise ValueError(f"Cannot verify that skill '{name}' is unlocked.")


def _source(skills: edits.Skills, name: str, umbrella: str, rows: Mapping[str, Any]) -> SkillEntry:
    catalog = load_catalog(skills.settings)
    entry, target = catalog.lookup(name), catalog.lookup(umbrella)
    if not isinstance(entry, SkillEntry) or name != entry.name or not curator_library.safe_name(name):
        raise ValueError("Use the unambiguous skill name for consolidation.")
    if (not isinstance(target, SkillEntry) or target.skill_dir == entry.skill_dir
            or target.is_disabled(skills.settings.disabled_for("curator"))):
        raise ValueError("The absorbed_into skill must be a different, available skill.")
    _folder(skills, target.skill_dir)
    local = skills.local
    source = curator_library.origin(entry, curator_library.builtin_names(local), hub.installed(local))
    names = {entry.name, entry.skill_dir.name}
    _locked(rows, names)
    if source != "agent" or names & ESSENTIAL_SKILLS or not curator_library.managed(rows.get(name, {})):
        raise ValueError(f"Skill '{name}' is not curator-managed. Only agent-created or adopted skills qualify.")
    if any(rows.get(n, {}).get("pinned") for n in names):
        raise ValueError(f"Skill '{name}' is pinned.")
    curator_library.check_tree(contained(local, entry.rel))
    return entry


def _target(path: Path, action: str, args: Mapping[str, Any]) -> Path:
    file = args.get("file_path")
    if action == "edit" or (action == "patch" and (args.get("content") or not file)):
        return contained(path, "SKILL.md")
    if not isinstance(file, str) or edits.file_path_error(file):
        raise ValueError("Invalid supporting file path.")
    return contained(path, file)


def check(skills: edits.Skills, action: str, name: str, args: Mapping[str, Any],
          viewed: set[str] | None, *, curator: bool = False) -> dict[str, Any] | None:
    """Before staging or mutating. A foreground edit follows its normal lock and approval rules."""
    if viewed is None:
        return None
    try:
        contained(skills.settings.home, "skills/.usage.json")
        if action == "create":
            if curator and (skills.settings.create_dir or name in ESSENTIAL_SKILLS
                            or name in skills.settings.disabled_for("curator")):
                raise ValueError("Curator reviews may create only enabled, local skills.")
            category = args.get("category")
            if error := edits.name_error(name) or edits.category_error(category):
                raise ValueError(error)
            contained(skills.settings.create_dir or skills.local, f"{str(category or '').strip()}/{name}".lstrip("/"))
            return None
        rows = records._read_usage(skills.local)
        path = skills.find(name)
        if path is None:
            if action == "delete":
                return edits.refuse(edits.not_found(skills, name))
            return None  # The handler reports a missing skill. It may also be created earlier in this batch.
        _folder(skills, path)
        _locked(rows, {name, Path(name).name, path.name})
        if curator:
            entry = load_catalog(skills.settings).lookup(name)
            if not isinstance(entry, SkillEntry) or entry.skill_dir != path:
                raise ValueError("Cannot verify this skill belongs to the current review.")
            curator_library.require_candidate(skills.settings, entry)
        if action == "delete":
            umbrella = args.get("absorbed_into")
            if not isinstance(umbrella, str) or not umbrella.strip():
                return edits.refuse(f"Refusing background curator delete of skill '{name}': pass absorbed_into with "
                                    "the existing umbrella skill to record a consolidation.", _fail_closed=True)
            _source(skills, name, umbrella.strip(), rows)
            if curator:
                target = load_catalog(skills.settings).lookup(umbrella.strip())
                if not isinstance(target, SkillEntry):
                    raise ValueError("Cannot verify the destination skill.")
                curator_library.require_candidate(skills.settings, target)
                if (document(path / "SKILL.md")[1] not in viewed or
                        document(target.path)[1] not in viewed):
                    raise ValueError("Read the current source and destination before archiving.")
            return None
        target = _target(path, action, args)
        if target.exists() and (not target.is_file() or document(target)[1] not in viewed):
            label = target.relative_to(path)
            return edits.refuse(f"Refusing background curator {action} for skill '{name}': the current {label} "
                                "content has not been loaded in this review turn. Call skill_view(name) for SKILL.md, "
                                "or skill_view(name, file_path=...) for a supporting file, then retry the write using "
                                "the content just returned.", _read_before_write_required=True)
    except (ValueError, OSError) as error:
        return edits.refuse(f"Refusing background curator {action} for skill '{name}': {error}")
    return None


def archive(ctx: ToolContext, skills: edits.Skills, name: str, target: str) -> dict[str, Any]:
    """Only the autonomous delete path. Hold source and destination locks throughout the move."""
    change = curator_library.Changes(skills.settings, ledger=False)
    umbrella = target.strip()

    def move(rows: dict[str, Any]) -> None:
        if ctx.state.curator == "live":
            refusal = check(skills, "delete", name, {"absorbed_into": umbrella}, ctx.state.reviewed_skills,
                            curator=True)
            if refusal:
                raise ValueError(refusal["error"])
        entry = _source(skills, name, umbrella, rows)
        ctx.check_profile()
        plan = curator_jobs.forward(ctx, skills, current, name, umbrella, change.rollback)
        if ctx.state.curator == "live":
            change.commit.callback(ctx.state.curator_merges.append, plan)
        ctx.check_profile()
        change.move(name, entry.skill_dir, rows[name], builtin=False, archive=True, actor="curator")

    try:
        with curator_jobs.store(ctx).editing() as current:
            change.apply(move)
    except (OSError, ValueError, jobs.StoreError) as error:
        return edits.refuse(f"Failed to archive '{name}': {error}")
    return {"success": True, "archived": True,
            "message": f"Skill '{name}' archived. Content absorbed into '{umbrella}'."}
