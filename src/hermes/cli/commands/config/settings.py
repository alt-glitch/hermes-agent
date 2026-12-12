"""Skill settings shared by config show and the interactive migration."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.commands.config.read import Profile


@dataclass(frozen=True, slots=True)
class Setting:
    skill: str
    key: str
    description: str
    prompt: str
    default: str

    @property
    def path(self) -> tuple[str, ...]:
        return ("skills", "config", *self.key.split("."))


def declarations(profile: Profile) -> list[Setting]:
    from hermes.core.config.store import Config
    from hermes.tools.knowledge.skills.catalog import iter_skill_files, search_roots
    from hermes.tools.knowledge.skills.manifest import Manifest, read_manifest
    from hermes.tools.knowledge.skills.settings import SkillSettings

    settings = SkillSettings.parse(profile.home, Config(profile.config), profile.env)
    platform = profile.env.get("HERMES_PLATFORM") or profile.env.get("HERMES_SESSION_PLATFORM")
    disabled = settings.disabled_for(platform)
    found: dict[str, Setting] = {}
    for root in search_roots(settings):
        for path in iter_skill_files(root.path):
            manifest = read_manifest(path, lenient=True)
            if not isinstance(manifest, Manifest) or not settings.platform_ok(manifest.platforms):
                continue
            skill = manifest.name or path.parent.name
            if skill in disabled:
                continue
            raw = manifest.hermes.get("config")
            for item in raw if isinstance(raw, list) else [raw]:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("key", "")).strip()
                description = str(item.get("description", "")).strip()
                if key and description and key not in found:
                    prompt = str(item.get("prompt") or "").strip() or description
                    default = "" if item.get("default") is None else str(item["default"])
                    found[key] = Setting(skill, key, description, prompt, default)
    return list(found.values())
