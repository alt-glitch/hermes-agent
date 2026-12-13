"""Manage the selected profile's repository trust list without modifying the checkout."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING
from hermes.core.config.views import SkillsSection

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.skills import SkillsProject, SkillsUntrust
    from hermes.core.config.yaml import Document


def trust(ctx: Context[SkillsProject]) -> int:
    return _set(ctx, True)


def untrust(ctx: Context[SkillsUntrust]) -> int:
    return _set(ctx, False)


def _set(ctx: Context[SkillsProject] | Context[SkillsUntrust], enabled: bool) -> int:
    from hermes.core import paths
    from hermes.core.config.store import ConfigStore, Unreadable
    from hermes.core.config.yaml import MISSING
    from hermes.tools.knowledge.skills import TIER_PROJECT, SkillSettings, load_catalog, project

    if ctx.ignores_user_config:
        print("Project trust needs access to the profile configuration.", file=sys.stderr)
        return 1
    env = ctx.environ
    store = ConfigStore(ctx.home.path)
    changed = False
    try:
        cwd = Path(env.get("TERMINAL_CWD") or Path.cwd())
        if ctx.args.path:
            root = Path(paths.expand_user(ctx.args.path, env)).resolve()
            if enabled and not root.is_dir():
                raise ValueError(f"Not a directory: {root}")
        else:
            found = project.root(cwd, env)
            if found is None:
                raise ValueError("Not inside a git checkout. Run from a project directory or pass the project root.")
            root = found

        def edit(doc: Document) -> None:
            nonlocal changed
            key = ("skills", "trusted_project_dirs")
            before = doc.get(key)
            if before is MISSING or before is None:
                before = []
            entries = [before] if isinstance(before, str) else before
            if not isinstance(entries, list) or not all(isinstance(item, str) for item in entries):
                raise ValueError("Expected a list of paths in skills.trusted_project_dirs.")
            other = [item for item in entries if not project.matches(root, item, env)]
            if enabled == (len(other) != len(entries)):
                return
            doc.set(key, [*other, str(root)] if enabled else other)
            changed = True

        store.update(edit)
        if not enabled:
            print(f"Untrusted: {root}" if changed else f"{root} was not trusted.")
            return 0
        print(f"Trusted: {root}" if changed else f"Already trusted: {root}")
        config = store.load(lookup=env.get)
        settings = SkillSettings.parse(ctx.home, config, env, cwd=root)
        count = sum(e.root.tier == TIER_PROJECT for e in load_catalog(settings).loadable())
        if count:
            print(f"{count} project skill(s) will load in sessions started inside this repo "
                  "(they take precedence over same-named profile skills).")
        elif not SkillsSection.of(config).project_discovery:
            print("Project skill discovery is disabled in this profile.")
        else:
            print("No project skills found yet — add them under .hermes/skills or .agents/skills.")
        return 0
    except (OSError, ValueError, Unreadable) as error:
        print(error, file=sys.stderr)
        return 1
