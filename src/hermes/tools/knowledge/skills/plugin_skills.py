"""Skills a plugin ships (`[plugin] skills = "skills/"`, a folder of `SKILL.md` folders).

`main` registers them as `<plugin>:<skill>` (`register_skill`): read-only, never copied into the profile's
skills tree, listed by skills_list and the system prompt's index under the "plugin" category while the plugin
is enabled, and served by skill_view under the qualified name with a bundle banner naming the plugin's other
skills. The host (`hermes.agent`) finds them from the enabled plugins and hands them in as `PluginSkill`s.
"""

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.tools.knowledge.skills import view
from hermes.tools.knowledge.skills.catalog import SkillRecord
from hermes.tools.knowledge.skills.manifest import Manifest, ManifestError, parse_manifest
from hermes.tools.knowledge.skills.settings import SkillSettings, clip_description

if TYPE_CHECKING:
    from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

_NAME = re.compile(r"[A-Za-z0-9_-]+")
CATEGORY = "plugin"
MAX_DESCRIPTION = 1024


@dataclass(frozen=True, slots=True)
class PluginSkill:
    plugin: str                        # the namespace: the plugin's id
    bare: str                          # the skill's folder name
    skill_md: Path

    @property
    def name(self) -> str:
        return f"{self.plugin}:{self.bare}"


def found(plugin: str, skills_dir: Path) -> tuple[PluginSkill, ...]:
    """Each folder under *skills_dir* holding a `SKILL.md`, named by its folder (first by path wins)."""
    if not _NAME.fullmatch(plugin) or not skills_dir.is_dir():
        return ()
    out: dict[str, PluginSkill] = {}
    for skill_md in sorted(skills_dir.rglob("SKILL.md")):
        bare = skill_md.parent.name
        if skill_md.parent != skills_dir and _NAME.fullmatch(bare) and skill_md.is_file():
            out.setdefault(bare, PluginSkill(plugin, bare, skill_md))
    return tuple(out.values())


def _manifest(skill: PluginSkill) -> Manifest | None:
    try:
        parsed = parse_manifest(view.read_text(skill.skill_md), lenient=True)
    except OSError:
        return None
    return None if isinstance(parsed, ManifestError) else parsed


def offered(skills: Iterable[PluginSkill], settings: SkillSettings,
            platform: str) -> list[tuple[PluginSkill, SkillRecord]]:
    """The skills a listing may show: enabled by name, for this OS, environment and apps."""
    disabled = settings.disabled_for(platform)
    out = []
    for skill in skills:
        manifest = None if skill.name in disabled else _manifest(skill)
        if manifest is None:
            continue
        record = SkillRecord.of(manifest, skill.bare)
        if settings.offerable(record.platforms, record.environments, record.requires_apps):
            out.append((skill, record))
    return out


def list_rows(skills: Iterable[PluginSkill], settings: SkillSettings, platform: str) -> list[dict[str, str]]:
    """skills_list rows, as `main`'s `list_plugin_skill_metadata` gives them."""
    return [{"name": s.name, "description": _clip(r.description), "category": CATEGORY}
            for s, r in offered(skills, settings, platform)]


def index_rows(skills: Iterable[PluginSkill], settings: SkillSettings,
               platform: str) -> list[tuple[str, str, SkillRecord]]:
    """(qualified name, index description, record) for the system prompt's index; the caller applies the
    activation conditions it applies to every skill."""
    return [(s.name, clip_description(r.index_description(), settings.desc_limit) or r.summary, r)
            for s, r in offered(skills, settings, platform)]


def _clip(description: str) -> str:
    return description if len(description) <= MAX_DESCRIPTION else description[:MAX_DESCRIPTION - 3] + "..."


def resolve(name: str, skills: tuple[PluginSkill, ...]) -> PluginSkill | str | None:
    """The skill a `plugin:skill` name names (also `plugin:<plugin>:<skill>`, as models copy the index's
    heading), the error result when the plugin exists but not the skill, or None (not a plugin's: the
    caller looks on disk, where `category:skill` also answers)."""
    namespace, _, bare = name.partition(":")
    if namespace == CATEGORY and ":" in bare:
        namespace, _, bare = bare.partition(":")
    ours = [s for s in skills if s.plugin == namespace]
    if not ours:
        return None
    if hit := next((s for s in ours if s.bare == bare), None):
        return hit
    return view.fail(f"Skill '{bare}' not found in plugin '{namespace}'.",
                     available_skills=[s.name for s in sorted(ours, key=lambda s: s.bare)],
                     hint=f"The '{namespace}' plugin provides {len(ours)} skill(s).")


def serve(skill: PluginSkill, skills: tuple[PluginSkill, ...], linked: str | None, settings: SkillSettings,
          ctx: ToolContext) -> str:
    """`main`'s `_serve_plugin_skill`: the guards, then the *linked* file or the content under the banner."""
    platform = ctx.platform
    name = skill.name
    try:
        content = view.read_text(skill.skill_md)
    except OSError as e:
        return view.fail(f"Failed to read skill '{name}': {e}")
    parsed = parse_manifest(content, lenient=True)
    manifest = parsed if isinstance(parsed, Manifest) else None
    if name in settings.disabled_for(platform):
        return view.fail(f"Skill '{name}' is disabled.")
    if manifest is not None and not settings.platform_ok(manifest.platforms):
        return view.fail(f"Skill '{name}' is not supported on this platform.", readiness_status="unsupported")
    skill_dir = skill.skill_md.parent
    if linked:
        return view.serve_file(skill_dir, linked, name)
    view.warn_if_suspicious(name, skill.skill_md, content, [skill_dir])
    siblings = sorted(s.bare for s in skills if s.plugin == skill.plugin and s.bare != skill.bare)
    banner = f"[Bundle context: This skill is part of the '{skill.plugin}' plugin." + (
        f"\nSibling skills: {', '.join(siblings)}.\nUse qualified form to invoke siblings "
        f"(e.g. {skill.plugin}:{siblings[0]})." if siblings else "") + "]\n\n"
    links = view.linked_files(skill_dir)
    shown = banner + view.preprocess(content, skill_dir, ctx.session_id, settings)
    return view.dumps({
        "success": True, "name": name, "content": shown,
        "description": _clip(manifest.description if manifest else ""), "linked_files": links or None,
        "readiness_status": "available", "skill_dir": str(skill_dir)})
