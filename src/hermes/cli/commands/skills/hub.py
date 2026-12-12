"""Browse the optional catalog and manage reviewed packages in the selected profile."""

import json
import sys
from typing import TYPE_CHECKING

from hermes.cli.commands.skills import _config

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.skills import SkillsBrowse, SkillsInspect, SkillsInstall, SkillsSearch, SkillsUninstall
    from hermes.tools.knowledge.skills.hub_sources import Offer, Package


def _rows(ctx: Context[object], source: str, query: str = "") -> list[Offer]:
    from hermes.tools.knowledge.skills.hub_index import search
    from hermes.tools.net import UrlPolicy

    policy = UrlPolicy.from_settings(_config(ctx), ctx.environ)
    result = search(ctx.home.path / "skills", ctx.environ, query, source=source, policy=policy)
    if result.stale:
        print("Could not refresh the Skills Hub index. Showing local and previously saved results.", file=sys.stderr)
    return list(result.rows)


def _print(ctx: Context[object], rows: list[Offer], title: str) -> int:
    from hermes.cli.box_table import console_width, table

    if not rows:
        print("No skills found matching your query.")
        return 0
    for line in table(title, ("Name", "Description", "Identifier"),
                      [[r.name, r.description[:100], r.identifier] for r in rows], console_width(ctx.environ)):
        print(line)
    return 0


def search(ctx: Context[SkillsSearch]) -> int:
    args = ctx.args
    try:
        rows = _rows(ctx, args.source, args.query)[:max(args.limit, 0)]
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps([{"name": row.name, "identifier": row.identifier, "source": row.source,
                           "trust_level": row.trust, "description": row.description}
                          for row in rows], indent=2))
        return 0
    return _print(ctx, rows, f"Skills Hub — {len(rows)} result(s)")


def browse(ctx: Context[SkillsBrowse]) -> int:
    args = ctx.args
    try:
        rows = _rows(ctx, args.source)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    size = max(1, args.size)
    pages = max(1, (len(rows) + size - 1) // size)
    page = min(max(1, args.page), pages)
    return _print(ctx, rows[(page - 1) * size:page * size], f"Skills Hub — page {page} of {pages}")


def _review(ctx: Context[object], identifier: str, name: str = "") -> Package:
    from hermes.tools.knowledge.skills import hub, hub_sources
    from hermes.tools.net import UrlPolicy

    policy = UrlPolicy.from_settings(_config(ctx), ctx.environ)
    package = hub_sources.fetch(hub_sources.optional_skills_dir(ctx.environ), identifier, ctx.environ,
                                name=name, policy=policy)
    result = hub.review(package)
    print(f"{package.name} · {package.offer.identifier} · {result.trust} · {result.verdict}")
    if package.offer.upstream:
        print(f"Maintained upstream by {package.offer.upstream}.")
    for path in sorted(package.files):
        print(f"  {path}")
    for finding in result.findings:
        print(finding)
    return package


def inspect(ctx: Context[SkillsInspect]) -> int:
    try:
        package = _review(ctx, ctx.args.identifier)
        print(package.files["SKILL.md"].decode("utf-8-sig"))
        return 0
    except (ValueError, OSError) as error:
        print(error, file=sys.stderr)
        return 1


def _confirm(what: str) -> bool:
    print(f"{what} [y/N] ", end="", flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def install(ctx: Context[SkillsInstall]) -> int:
    from hermes.tools.knowledge.skills import SkillSettings, hub
    from hermes.tools.knowledge.skills.bundled import Bundled

    args = ctx.args
    try:
        settings = SkillSettings.parse(ctx.home, _config(ctx), ctx.environ)
        if not args.name and not args.identifier.startswith(("official/", "https://", "http://")):
            bundled = Bundled.read(ctx.home, settings, ctx.environ)
            if skill := bundled.match(args.identifier):
                target = bundled.restore(skill, replace=False)
                print(f"Built-in skill {skill} is available at {target}")
                return 0
        package = _review(ctx, args.identifier, args.name)
        if not args.yes and not _confirm(f"Install {package.name} into {ctx.home.profile.name}?"):
            print("Cancelled.")
            return 1
        target = hub.install(ctx.home, settings, package, package.revision, category=args.category, force=args.force)
        print(f"Installed {package.name} at {target}")
        return 0
    except (ValueError, OSError) as error:
        print(error, file=sys.stderr)
        return 1


def uninstall(ctx: Context[SkillsUninstall]) -> int:
    from hermes.tools.knowledge.skills import SkillSettings, hub

    name = ctx.args.name
    try:
        settings = SkillSettings.parse(ctx.home, _config(ctx), ctx.environ)
        if not ctx.args.yes and not _confirm(f"Uninstall {name} from {ctx.home.profile.name}?"):
            print("Cancelled.")
            return 1
        backup = hub.uninstall(ctx.home, settings, name)
        print(f"Uninstalled {name}.")
        if backup is not None:
            print(f"Backup at {backup}")
        return 0
    except (ValueError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
