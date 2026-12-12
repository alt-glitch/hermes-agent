"""Portable Hub configuration. Snapshots describe sources and choices, never credentials or files."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import Context

if TYPE_CHECKING:
    from hermes.cli.table.skills import SkillsExport, SkillsImport, SkillsTapAdd, SkillsTapRemove


def _tap(ctx: Context[object], repo: str, remove: bool) -> int:
    from hermes.tools.knowledge.skills.hub_index import change_tap

    try:
        changed = change_tap(ctx.home.path / "skills", repo, remove=remove)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    if remove:
        message = "Removed tap" if changed else "Error: Tap not found"
    else:
        message = "Added tap" if changed else "Tap already exists"
    print(f"{message}: {repo}")
    return 0


def add(ctx: Context[SkillsTapAdd]) -> int:
    return _tap(ctx, ctx.args.repo, False)


def remove(ctx: Context[SkillsTapRemove]) -> int:
    return _tap(ctx, ctx.args.name, True)


def export(ctx: Context[SkillsExport]) -> int:
    from urllib.parse import urlsplit

    from hermes.core.fs import atomic_write
    from hermes.tools.knowledge.skills import hub, hub_index
    from hermes.tools.knowledge.skills.hub_sources import install_dir
    from hermes.tools.net import url_carries_secret

    local = ctx.home.path / "skills"
    try:
        skills = []
        for name, row in hub.installed(local).items():
            installed = install_dir(local, row.get("install_path"), name)
            category = installed.parent.relative_to(local).as_posix()
            identifier = str(row.get("identifier") or "")
            if urlsplit(identifier).username is not None or url_carries_secret(identifier):
                raise ValueError(f"Cannot export {name!r} because the skill source contains a credential.")
            skills.append({"name": name, "source": row.get("source", ""), "identifier": identifier,
                           "category": "" if category == "." else category})
        taps = [{"repo": t["repo"], "path": t.get("path", "skills/")} for t in hub_index.taps(local)]
        data = {"hermes_version": "0.1.0", "exported_at": datetime.now(UTC).isoformat(),
                "skills": skills, "taps": taps}
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        if ctx.args.output == "-":
            sys.stdout.write(payload)
        else:
            atomic_write(Path(ctx.args.output), payload, mode=0o600)
            print(f"Snapshot exported: {ctx.args.output}")
            print(f"{len(skills)} skill(s), {len(taps)} tap(s)")
        return 0
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


def _rows(data: Any, key: str, fields: tuple[str, ...]) -> list[dict[str, str]]:
    items = data.get(key, []) if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(
        isinstance(item, dict) and all(isinstance(item.get(field, ""), str) for field in fields)
        for item in items
    ):
        raise ValueError(f"Invalid {key} in the skill snapshot.")
    return items


def restore(ctx: Context[SkillsImport]) -> int:
    from hermes.cli.commands.skills.hub import install
    from hermes.cli.table.skills import SkillsInstall
    from hermes.tools.knowledge.skills import hub_index
    from hermes.tools.knowledge.skills.hub_sources import pinned_identifier

    try:
        data = json.loads(Path(ctx.args.input).read_text(encoding="utf-8-sig"))
        taps = _rows(data, "taps", ("repo", "path"))
        entries = _rows(data, "skills", ("name", "identifier", "category", "source"))
        for tap in taps:
            hub_index.change_tap(ctx.home.path / "skills", tap.get("repo", ""), path=tap.get("path", "skills/"))
        if taps:
            print(f"Restored {len(taps)} tap(s)")
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    failures = []
    for entry in entries:
        identifier = entry.get("identifier", "")
        name = entry.get("name", "")
        try:
            if not identifier:
                raise ValueError(f"No identifier for {name!r} in the skill snapshot.")
            if source := entry.get("source"):
                identifier = pinned_identifier(source, identifier)
        except ValueError as error:
            print(error, file=sys.stderr)
            failures.append(name or identifier)
            continue
        args = SkillsInstall.defaults()
        args.name, args.identifier, args.category = name, identifier, entry.get("category", "")
        args.force = ctx.args.force
        if install(Context(ctx.invocation, ctx.home, ctx.environ, args, ctx.config_ignored)):
            failures.append(name or identifier)
    if failures:
        print("Snapshot import incomplete. Not installed: " + ", ".join(failures), file=sys.stderr)
        return 1
    print("Snapshot import complete.")
    return 0
