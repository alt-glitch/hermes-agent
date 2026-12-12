"""The slash commands skills and skill bundles add: `/<skill-slug>` for each skill this host can
offer, and `/<bundle-slug>` for each `<home>/skill-bundles/*.yaml` (a bundle wins a shared slug)."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.slash.reply import Host
    from hermes.tools.knowledge.skills import Catalog, SkillEntry, SkillSettings

_SCAN_SKIP = frozenset({".git", ".github", ".hub", ".archive", ".locks"})


@dataclass(frozen=True, slots=True)
class SkillCommand:
    name: str
    description: str


@dataclass(frozen=True, slots=True)
class Bundle:
    name: str
    description: str
    skills: tuple[str, ...]


def slug(name: str) -> str:
    """`Foo Bar` -> `foo-bar`: the /command a skill or bundle name registers as."""
    cleaned = re.sub(r"[^\w-]", "", name.lower().replace(" ", "-").replace("_", "-"))
    return re.sub(r"-{2,}", "-", cleaned).strip("-")


def _taken(name: str) -> bool:
    from hermes.slash.registry import registry

    table, key = registry(), slug(name)
    return bool(key) and (table.resolve(key) is not None or table.replacement(key) is not None)


def collision_note(name: str) -> str | None:
    """Why a skill named *name* has no /command: a built-in (or retired) command holds its slug."""
    if not _taken(name):
        return None
    return f"slash command /{slug(name)} unavailable — name taken by built-in; use /skill {name}"


def _settings(host: Host) -> SkillSettings:
    from hermes.core.config.store import Config
    from hermes.plugins import profile_skill_dirs
    from hermes.tools.knowledge.skills import SkillSettings

    config = Config(host.config)
    return SkillSettings.parse(host.home, config, host.environ, cwd=host.cwd,
                               plugin_dirs=profile_skill_dirs(host.home, config, host.environ, host.cwd))


def skill_commands(host: Host) -> dict[str, SkillCommand]:
    """`/slug` -> the skill it loads: unique skills this host can offer and has not disabled, first
    name wins, a slug a built-in command holds is skipped."""
    from hermes.tools.knowledge.skills import load_catalog

    settings = _settings(host)
    commands = command_entries(settings, load_catalog(settings), host.surface.value)
    return {key: SkillCommand(entry.name, entry.record.description or entry.record.summary[:80]
                              or f"Invoke the {entry.name} skill") for key, entry in commands.items()}


def command_entries(settings: SkillSettings, catalog: Catalog, platform: str) -> dict[str, SkillEntry]:
    """Bind each /command to one concrete file for both completion and execution."""
    disabled = settings.disabled_for(platform)
    found: dict[str, SkillEntry] = {}
    seen: set[str] = set()
    for entry in catalog.entries:
        if entry.load_name is None or _SCAN_SKIP.intersection(entry.path.parts) or not entry.offerable(settings):
            continue
        name = entry.name
        if name in seen or entry.is_disabled(disabled):
            continue
        seen.add(name)
        key = slug(name.replace(":", "-") if entry.root.plugin else name)
        if not key or _taken(name) or f"/{key}" in found:
            continue
        found[f"/{key}"] = entry
    return found


def collision_notes(host: Host) -> list[str]:
    """The note for every skill a built-in command shadows."""
    from hermes.tools.knowledge.skills import load_catalog

    settings = _settings(host)
    names = sorted({entry.name for entry in load_catalog(settings).entries})
    return [note for name in names if (note := collision_note(name))]


def bundles(home: Path) -> dict[str, Bundle]:
    """`/slug` -> bundle, from `<home>/skill-bundles/*.yaml` then `*.yml`; a broken file is skipped."""
    folder = home / "skill-bundles"
    if not folder.is_dir():
        return {}
    found: dict[str, Bundle] = {}
    for path in [*sorted(folder.glob("*.yaml")), *sorted(folder.glob("*.yml"))]:
        bundle = _bundle(path)
        if bundle is not None and (key := f"/{slug(bundle.name)}") not in found:
            found[key] = bundle
    return found


def _bundle(path: Path) -> Bundle | None:
    from hermes.core.config import yaml

    try:
        data = yaml.parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, yaml.YamlError):
        return None
    if not isinstance(data, Mapping):
        return None
    name = str(data.get("name") or path.stem).strip()
    raw = data.get("skills") or []
    skills = tuple(str(s).strip() for s in raw if str(s).strip()) if isinstance(raw, list) else ()
    if not name or not skills or not slug(name):
        return None
    description = str(data.get("description") or "").strip() or f"Load {len(skills)} skills as a bundle"
    return Bundle(name, description, skills)
