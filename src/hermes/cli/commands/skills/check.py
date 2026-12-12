"""`hermes skills check [NAME]`: whether each hub-installed skill (`skills/.hub/lock.json`) still
matches its source.

An entry is `invalid_install` when its recorded path is unsafe (absolute, `..`, a symlink on the
way, not ending in the skill's name), `orphaned` when that directory is gone. An `official` skill is
compared with this checkout's `optional-skills/` copy: the hash of its files against the
`content_hash` recorded at install, `up_to_date` or `update_available`.

The local update check works offline. A skill whose source is a registry (skills.sh, GitHub,
ClawHub, a URL), an official catalog stub whose content lives in another repository, or an official
skill this checkout does not ship is `unavailable`: main's word for a source it could not fetch.
Nothing is written (main writes nothing either: no `.hub`, no cache, no lock).
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.tools.knowledge.skills.hub_sources import install_dir, official_hash, optional_skills_dir

if TYPE_CHECKING:
    from collections.abc import Mapping

    from hermes.cli.context import Context
    from hermes.cli.table.skills import SkillsCheck

ORPHANED_NOTE = ("— lock-file entries whose local directory is missing or replaced by a non-directory. For "
                 "missing directories, remove the stale entry with: hermes skills uninstall <name>\n")


@dataclass(frozen=True, slots=True)
class Checked:
    name: str
    source: str
    status: str  # invalid_install | orphaned | unavailable | up_to_date | update_available


def check(ctx: Context[SkillsCheck]) -> int:
    from hermes.cli.box_table import console_width, table, wrap

    width = console_width(ctx.environ)
    results = checked(ctx.home.path / "skills", optional_skills_dir(ctx.environ), ctx.args.name)
    if not results:
        for line in wrap("No hub-installed skills to check.\n", width):
            print(line)
        return 0
    for line in table("Skill Updates", ("Name", "Source", "Status"), [[r.name, r.source, r.status] for r in results],
                      width):
        print(line)
    updates = sum(r.status == "update_available" for r in results)
    lines = [f"{updates} update(s) available across {len(results)} checked skill(s)\n"]
    if orphaned := [r.name for r in results if r.status == "orphaned"]:
        lines.append(f"Orphaned: {', '.join(orphaned)} {ORPHANED_NOTE}")
    for text in lines:
        for line in wrap(text, width):
            print(line)
    return 0


def checked(skills: Path, optional: Path, only: str | None = None) -> list[Checked]:
    out = []
    for name, entry in _installed(skills / ".hub" / "lock.json"):
        if only and name != only:
            continue
        source = str(entry.get("source", ""))
        try:
            folder = install_dir(skills, entry.get("install_path", ""), name)
        except (ValueError, OSError, RuntimeError):
            out.append(Checked(name, source, "invalid_install"))
            continue
        if not folder.is_dir():
            out.append(Checked(name, source, "orphaned"))
            continue
        latest = official_hash(optional, str(entry.get("identifier", ""))) if source == "official" else None
        if latest is None:
            out.append(Checked(name, source, "unavailable"))
        else:
            same = entry.get("content_hash", "") == latest
            out.append(Checked(name, source, "up_to_date" if same else "update_available"))
    return out


def _installed(lock: Path) -> list[tuple[str, Mapping[str, Any]]]:
    try:
        data = json.loads(lock.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    found = data.get("installed") if isinstance(data, dict) else None
    return [(str(k), v) for k, v in found.items() if isinstance(v, dict)] if isinstance(found, dict) else []
