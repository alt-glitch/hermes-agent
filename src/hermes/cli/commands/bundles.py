"""Manage one profile's skill bundles. Readers always see the last complete YAML file."""

from pathlib import Path

from hermes.cli.box_table import console_width, table
from hermes.cli.context import Context
from hermes.cli.table.bundles import Create, Name
from hermes.core import fs
from hermes.core.config import yaml
from hermes.core.text import sanitize_display_text
from hermes.slash.skills import bundle_folder, bundles, slug


def list_bundles(ctx: Context[object]) -> int:
    found = bundles(ctx.home.path, ctx.environ)
    if not found:
        print("No bundles installed yet. Create one with:\n"
              "  hermes bundles create <name> --skill skill1 --skill skill2")
    else:
        rows = [[key, b.name, str(len(b.skills)), b.description] for key, b in sorted(found.items())]
        for line in table(f"Skill Bundles ({len(rows)})", ("Command", "Name", "Skills", "Description"),
                          rows, console_width(ctx.environ)):
            print(sanitize_display_text(line))
    print(f"Bundles directory: {bundle_folder(ctx.home.path, ctx.environ)}")
    return 0


def show(ctx: Context[Name]) -> int:
    key = "/" + slug(ctx.args.name)
    bundle = bundles(ctx.home.path, ctx.environ).get(key)
    if bundle is None:
        print(f"Bundle {ctx.args.name!r} not found.")
        return 1
    print(sanitize_display_text(f"{key}  {bundle.name}\n  {bundle.description}\n  File: {bundle.path}"))
    print(f"  Skills ({len(bundle.skills)}):")
    for skill in bundle.skills:
        print(f"    - {sanitize_display_text(skill)}")
    if bundle.instruction:
        print("  Instruction:\n    " + sanitize_display_text(bundle.instruction))
    return 0


def _members(args: Create) -> list[str]:
    if args.skill:
        return [member.strip() for member in args.skill if member.strip()]
    print("No skills passed via --skill. Enter one skill name per line.\nSubmit an empty line to finish.")
    members: list[str] = []
    while member := input("skill> ").strip():
        members.append(member)
    return members


def _save(folder: Path, key: str, args: Create, members: list[str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    body = {"name": args.name.strip(), "skills": members}
    if args.description:
        body["description"] = args.description
    if args.instruction:
        body["instruction"] = args.instruction
    path = folder / f"{key}.yaml"
    with fs.FileLock(folder / ".bundles.lock"):
        if path.is_symlink():
            raise ValueError(f"Cannot overwrite a linked bundle at {path}")
        if path.exists() and not args.force:
            raise FileExistsError(f"Bundle already exists at {path}\nPass --force to overwrite.")
        fs.atomic_write(path, yaml.render(body))
    return path


def create(ctx: Context[Create]) -> int:
    args = ctx.args
    if not (key := slug(args.name.strip())):
        print(f"Bundle name {args.name!r} normalizes to an empty slug")
        return 1
    try:
        members = _members(args)
        if not members:
            print("A bundle must reference at least one skill.")
            return 1
        path = _save(bundle_folder(ctx.home.path, ctx.environ), key, args, members)
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.")
        return 1
    except (ValueError, OSError) as error:
        print(sanitize_display_text(str(error)))
        return 1
    print(f"Created bundle: {path}\n  Invoke with: /{key}  (loads {len(members)} skills)")
    return 0


def delete(ctx: Context[Name]) -> int:
    folder = bundle_folder(ctx.home.path, ctx.environ)
    try:
        with fs.FileLock(folder / ".bundles.lock"):
            found = bundles(ctx.home.path, ctx.environ).get("/" + slug(ctx.args.name))
            if not found:
                print(f"Bundle {ctx.args.name!r} not found.")
                return 1
            found.path.unlink()
    except OSError as error:
        print(sanitize_display_text(str(error)))
        return 1
    print(f"Deleted bundle: {found.path}")
    return 0


def reload(ctx: Context[object]) -> int:
    # No process-global cache to invalidate. Each consumer reopens the files on dispatch.
    print(f"No changes. {len(bundles(ctx.home.path, ctx.environ))} bundle(s) loaded.")
    return 0
