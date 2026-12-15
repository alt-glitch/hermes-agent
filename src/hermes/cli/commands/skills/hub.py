"""Browse the optional catalog and manage reviewed packages in the selected profile."""

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.cli.commands.skills import _config

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.skills import (
        SkillsAudit,
        SkillsBrowse,
        SkillsInspect,
        SkillsInstall,
        SkillsPublish,
        SkillsSearch,
        SkillsUninstall,
        SkillsUpdate,
    )
    from hermes.tools.knowledge.skills.hub_sources import Offer, Package


def _rows(ctx: Context[object], source: str, query: str = "", limit: int | None = None) -> list[Offer]:
    from hermes.tools.knowledge.skills.hub_index import BROWSE, SEARCH, search
    from hermes.tools.net import UrlPolicy

    policy = UrlPolicy.from_settings(_config(ctx), ctx.environ)
    result = search(ctx.home.path / "skills", ctx.environ, query, source=source, limit=limit, policy=policy,
                    each=SEARCH if query else BROWSE)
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
        rows = _rows(ctx, args.source, args.query, args.limit)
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
    from hermes.tools.knowledge.skills.hub_index import TRUST_RANK

    args = ctx.args
    try:
        rows = _rows(ctx, args.source)
        # main's _rank_and_page: by trust, the official catalog first within it, then by name.
        rows.sort(key=lambda r: (-TRUST_RANK.get(r.trust, 0), r.source != "official", r.name.lower()))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    size = max(1, args.size)
    pages = max(1, (len(rows) + size - 1) // size)
    page = min(max(1, args.page), pages)
    return _print(ctx, rows[(page - 1) * size:page * size], f"Skills Hub — page {page} of {pages}")


def _review(ctx: Context[object], identifier: str, name: str = "") -> Package:
    from hermes.tools.knowledge.skills import hub, hub_index, hub_sources
    from hermes.tools.net import UrlPolicy

    policy = UrlPolicy.from_settings(_config(ctx), ctx.environ)
    identifier = hub_index.target(ctx.home.path / "skills", ctx.environ, identifier, policy=policy)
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
    from hermes.tools.scheduling.blueprints import suggestions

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
        if suggestions.installed(ctx.home, target):
            print("This skill offers an automation. Run /suggestions to review it.")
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


def update(ctx: Context[SkillsUpdate]) -> int:
    from hermes.tools.knowledge.skills import SkillSettings, hub
    from hermes.tools.net import UrlPolicy

    config = _config(ctx)
    settings = SkillSettings.parse(ctx.home, config, ctx.environ)
    policy = UrlPolicy.from_settings(config, ctx.environ)
    updated, skipped, failed = 0, [], []
    try:
        for change in hub.updates(settings.local, ctx.environ, policy, name=ctx.args.name):
            if change.status == "up_to_date":
                continue
            if change.status != "update_available":
                print(f"{change.name}: {change.error or change.status}", file=sys.stderr)
                failed.append(change.name)
                continue
            if change.modified and not ctx.args.force:
                skipped.append(change.name)
                continue
            print(f"Updating: {change.name}")
            if change.review:
                print(f"Scan: {change.review.verdict} ({change.review.trust})")
                for finding in change.review.findings:
                    print(finding)
            try:
                backup = hub.update(ctx.home, settings, change, overwrite=ctx.args.force)
            except (ValueError, OSError) as error:
                print(f"{change.name}: {error}", file=sys.stderr)
                failed.append(change.name)
            else:
                updated += 1
                print(f"Backup at {backup}")
    except (ValueError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    if updated:
        print(f"Updated {updated} skill(s).")
    if skipped:
        print(f"{len(skipped)} skill(s) kept your local edits: {', '.join(skipped)}.")
        print("Overwrite with: hermes skills update <name> --force")
    if failed:
        print(f"Not updated: {', '.join(failed)}", file=sys.stderr)
        return 1
    if not updated and not skipped:
        print("No updates available.")
    return 0


def audit(ctx: Context[SkillsAudit]) -> int:
    from hermes.tools.knowledge.skills import guard, hub
    from hermes.tools.knowledge.skills.hub_sources import install_dir

    local = ctx.home.path / "skills"
    try:
        installed = hub.installed(local)
    except (ValueError, OSError) as error:
        print(error, file=sys.stderr)
        return 1
    selected = ctx.args.name
    if selected and selected not in installed:
        print(f"{selected!r} is not a hub-installed skill.", file=sys.stderr)
        return 1
    if not installed:
        print("No hub-installed skills to audit.")
        return 0
    failed = False
    for name, row in installed.items():
        if selected and name != selected:
            continue
        try:
            target = install_dir(local, row.get("install_path"), name)
            if not target.is_dir():
                raise ValueError("Installed skill directory is missing.")
            verdict, findings = guard.scan(target)
            print(f"Scan: {name}  Verdict: {verdict.upper()}")
            for finding in findings:
                print(f"  {finding.file}:{finding.line} {finding.severity}  {finding.description}")
            if ctx.args.deep:
                print(f"AST deep scan: {name}")
                hints = guard.dynamic_access(target)
                for hint in hints:
                    print(f"  {hint}")
                if hints:
                    print("  Review these hints before running the skill.")
                else:
                    print("  No dynamic import/access patterns detected.")
        except (ValueError, OSError) as error:
            print(f"{name}: {error}", file=sys.stderr)
            failed = True
    return int(failed)


def publish(ctx: Context[SkillsPublish]) -> int:
    """`main`'s publish: the skill must have a description and pass the guard's scan; GitHub gets a pull request
    from a fork, ClawHub takes submissions on its website."""
    from hermes.tools.knowledge.skills import guard, publish
    from hermes.tools.knowledge.skills.manifest import Manifest, read_manifest
    from hermes.tools.net import Http, UrlPolicy

    args = ctx.args
    path = Path(args.skill_path).expanduser()
    path = path if path.is_absolute() else ctx.home.path / "skills" / path
    if not (path / "SKILL.md").is_file():
        print(f"Error: No SKILL.md found at {path}", file=sys.stderr)
        return 1
    manifest = read_manifest(path / "SKILL.md", lenient=True)
    if not isinstance(manifest, Manifest) or not manifest.description:
        print("Error: SKILL.md must have a 'description' in frontmatter.", file=sys.stderr)
        return 1
    name = manifest.name or path.name
    print(f"Scanning '{name}' before publish...")
    verdict, findings = guard.scan(path)
    print(f"Scan: {name}  Verdict: {verdict.upper()}")
    for finding in findings:
        print(f"  {finding.file}:{finding.line} {finding.severity}  {finding.description}")
    if verdict == "dangerous":
        print("Cannot publish a skill with DANGEROUS verdict.")
        return 1
    if args.to == "clawhub":
        print(f"ClawHub publishing is not yet supported. Submit manually at {publish.CLAWHUB_SUBMIT}")
        return 1
    if not args.repo:
        print("Error: --repo required for GitHub publish.\n"
              "Usage: hermes skills publish <path> --to github --repo owner/repo", file=sys.stderr)
        return 1
    auth = publish.token(ctx.environ)
    if not auth:
        print(f"Error: GitHub authentication required.\nSet GITHUB_TOKEN in {ctx.home.path}/.env or run "
              "'gh auth login'.", file=sys.stderr)
        return 1
    print(f"Publishing '{name}' to {args.repo}...")
    http = Http(ctx.environ, policy=UrlPolicy.from_settings(_config(ctx), ctx.environ))
    done, message = publish.github(path, name, args.repo, auth, http)
    print(message if done else f"Error: {message}")
    return 0 if done else 1
