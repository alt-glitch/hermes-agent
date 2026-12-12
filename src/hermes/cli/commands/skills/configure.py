"""Choose skills for this profile globally or on a single platform."""

import sys
from typing import TYPE_CHECKING

from hermes.cli.commands.skills import _listed, _settings
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.core.text import sanitize_display_text
from hermes.services.setup.menu import Choice, Nav
from hermes.tools.knowledge.skills import ESSENTIAL_SKILLS, string_list
from hermes.tools.toolsets import Table

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.core.config.yaml import Document
    from hermes.tools.knowledge.skills import SkillEntry


def _select(labels: list[str]) -> int | None:
    for index, label in enumerate(labels, 1):
        print(f"  {index}. {label}")
    try:
        raw = input("  Select [1]: ").strip()
    except (KeyboardInterrupt, EOFError):
        return None
    return int(raw) - 1 if raw.isdecimal() and 1 <= int(raw) <= len(labels) else 0


def _groups(entries: list[SkillEntry], by_category: bool) -> tuple[list[str], list[set[str]]]:
    categories: dict[str, set[str]] = {}
    labels = []
    for entry in entries:
        category = entry.list_category or "uncategorized"
        name = entry.load_name or entry.name
        categories.setdefault(category, set()).add(name)
        labels.append(f"{name}  ({category})  —  {entry.record.description[:55]}")
    if by_category:
        labels = [f"{key} ({len(categories[key])} skills)" for key in sorted(categories)]
        groups = [categories[key] for key in sorted(categories)]
    else:
        groups = [{entry.load_name or entry.name} for entry in entries]
    return [sanitize_display_text(label) for label in labels], groups


def configure(ctx: Context[object]) -> int:
    if not sys.stdin.isatty():
        print("Error: 'hermes skills config' requires an interactive terminal.\n"
              "It cannot be run through a pipe or non-interactive subprocess.\n"
              "Run it directly in your terminal instead.", file=sys.stderr)
        return 1
    if ctx.ignores_user_config:
        print("Skill configuration needs access to the profile configuration.", file=sys.stderr)
        return 1
    settings = _settings(ctx)
    skills = [entry for entry in _listed(settings) if entry.name not in ESSENTIAL_SKILLS]
    if not skills:
        print("  No skills installed.")
        return 0
    platforms = [(None, "All platforms (global default)")]
    platforms.extend((k, row.label) for k, row in Table.load().platforms.items() if k != "api_server")
    print("\n  Configure skills for:")
    selected = _select([label for _, label in platforms])
    if selected is None:
        return 0
    platform, label = platforms[selected]
    print(f"\n  Configure for: {label}\n")
    if platform:
        # A platform cannot reverse a profile-wide exclusion.
        skills = [entry for entry in skills if not entry.is_disabled(settings.disabled_for(None))]
        if not skills:
            print("  All skills are disabled globally.")
            return 0
    mode = _select(["Toggle individual skills", "Toggle by category"])
    if mode is None:
        return 0
    disabled = settings.disabled_for(platform)
    labels, groups = _groups(skills, mode == 1)
    title = "Categories — toggle entire categories" if mode == 1 else f"Skills for {label}"
    before = {i for i, names in enumerate(groups) if names - disabled}
    selected_rows = Choice(title, labels, chosen=set(before), searchable=True).pick_many()
    if isinstance(selected_rows, Nav) or selected_rows == before:
        print("  No changes.")
        return 0
    enable = {name for i in selected_rows - before for name in groups[i]}
    disable = {name for i in before - selected_rows for name in groups[i]}
    path = ("skills", "platform_disabled", platform) if platform else ("skills", "disabled")

    def edit(doc: Document) -> None:
        current = {v.strip() for v in string_list(doc.get(path)) if v.strip()}
        doc.set(path, sorted((current | disable) - enable - ESSENTIAL_SKILLS))

    try:
        ConfigStore(ctx.home.path).update(edit)
    except (OSError, ValueError, Unreadable) as error:
        print(error, file=sys.stderr)
        return 1
    off = sum((entry.load_name or entry.name) in ((disabled | disable) - enable) for entry in skills)
    print(f"✓ Saved: {len(skills) - off} enabled, {off} disabled ({label}).")
    return 0
