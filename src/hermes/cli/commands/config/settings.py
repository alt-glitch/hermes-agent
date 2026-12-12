"""Skill settings shared by config show and the interactive migration."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.commands.config.read import Profile
    from hermes.tools.knowledge.skills import SkillSetting


def declarations(profile: Profile) -> list[SkillSetting]:
    from hermes.core.config.store import Config
    from hermes.tools.knowledge.skills import SkillSettings, declared_settings

    settings = SkillSettings.parse(profile.home, Config(profile.config), profile.env)
    platform = profile.env.get("HERMES_PLATFORM") or profile.env.get("HERMES_SESSION_PLATFORM")
    return declared_settings(settings, platform)
