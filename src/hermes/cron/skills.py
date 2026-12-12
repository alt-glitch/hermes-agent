"""Loading a job's skills for one run, through the same `skill_view` the model calls.

`main` loads each listed skill with `skill_view` (`cron/scheduler_prompt.py:207-271`): the profile's
catalog, its `skills.disabled` list, template and inline-shell preprocessing, and the usage count all
apply as when the model views the skill itself. A skill that does not load is skipped and named, so
the run still happens and the model is told to say so; a name two skills share in one tier is named
as ambiguous with the names that would load each.
"""

import json
import logging
from collections.abc import Callable, Mapping
from pathlib import Path

from hermes.core.config.store import Config
from hermes.core.home import Home
from hermes.core.json import JsonValue, as_object
from hermes.cron.prompt import Skill, SkillMissing

log = logging.getLogger("hermes.cron")

AMBIGUOUS = "Ambiguous skill name "

type SkillLoader = Callable[[str], Skill | SkillMissing]


def lookup_name(name: str, roots: tuple[Path, ...]) -> str:
    """A trusted absolute path to a skill (slash commands and cron may store one) as the relative
    name `skill_view` takes; anything else as written, without a leading slash."""
    path = Path(name).expanduser()
    if not path.is_absolute():
        return name.lstrip("/")
    for root in roots:
        if path.is_relative_to(root):
            return str(path.relative_to(root))
    try:
        return str(path.resolve().relative_to(roots[0].resolve())) if roots else name
    except ValueError:
        return name


def _label(name: str, payload: Mapping[str, JsonValue]) -> str:
    names = payload.get("load_names")
    if isinstance(names, list) and names:
        return f"{AMBIGUOUS}{name}: use one of {', '.join(str(n) for n in names)}"
    return name


def loader(home: Home, config: Config, environ: Mapping[str, str], job_label: str, *,
           workdir: str | None = None) -> SkillLoader:
    """A loader bound to one profile: its skills, its config, a cron-platform tool context."""
    from hermes.tools.knowledge.skills import SkillSettings
    from hermes.tools.knowledge.skills.tools import skill_view
    from hermes.tools.registry.types import ConversationState, ToolContext

    cwd = Path(workdir) if workdir else Path(home.path)
    from hermes.plugins import profile_skill_dirs

    settings = SkillSettings.parse(home, config, environ, cwd=cwd,
                                   plugin_dirs=profile_skill_dirs(home, config, environ, cwd))
    roots = (settings.local, *settings.project_dirs, *settings.external_dirs)
    ctx = ToolContext(home=home, cwd=cwd, environ=environ, config=config, session_id="", platform="cron",
                      plugin_skills=settings.plugin_dirs,
                      state=ConversationState(), async_delivery=False)

    def load(name: str) -> Skill | SkillMissing:
        try:
            payload = as_object(json.loads(skill_view({"name": lookup_name(name, roots)}, ctx))) or {}
        except (ValueError, OSError) as error:
            log.warning("Cron job '%s': skill '%s' could not be read, skipping — %s", job_label, name, error)
            return SkillMissing(name)
        label = _label(name, payload)
        if label != name:
            log.warning("Cron job '%s': %s — skipping", job_label, label)
            return SkillMissing(label)
        if payload.get("success") is not True:
            log.warning("Cron job '%s': skill not found, skipping — %s", job_label,
                        payload.get("error") or f"Failed to load skill '{name}'")
            return SkillMissing(name)
        content = payload.get("content")
        return Skill(name, content if isinstance(content, str) else "")

    return load
