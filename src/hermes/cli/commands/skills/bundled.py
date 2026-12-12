"""Choose whether the profile receives bundled skills, and restore edited copies."""

import sys
from typing import TYPE_CHECKING

from hermes.cli.commands.skills import _config
from hermes.cli.commands.skills.hub import _confirm

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.skills import SkillsOptIn, SkillsOptOut, SkillsRepair, SkillsReset
    from hermes.tools.knowledge.skills.bundled import Bundled


def _bundled(ctx: Context[object]) -> Bundled:
    from hermes.tools.knowledge.skills import SkillSettings
    from hermes.tools.knowledge.skills.bundled import Bundled

    settings = SkillSettings.parse(ctx.home, _config(ctx), ctx.environ)
    return Bundled.read(ctx.home, settings, ctx.environ)


def opt_out(ctx: Context[SkillsOptOut]) -> int:
    from hermes.tools.knowledge.skills.bundled import set_opt_out

    try:
        marker = set_opt_out(ctx.home, True)
        print(f"Opted out of bundled-skill seeding. Marker: {marker}")
        if not ctx.args.remove:
            print("Existing skills on disk were left in place.")
            return 0
        bundled = _bundled(ctx)
        approved = bundled.pristine()
        if not approved:
            print("No pristine bundled skills to remove.")
            return 0
        print(f"Will remove {len(approved)} unmodified bundled skill(s): {', '.join(approved)}")
        if not ctx.args.yes and not _confirm("Remove the listed skills?"):
            print("Marker kept. No skills deleted.")
            return 0
        removed = bundled.remove(approved)
        print(f"Removed {len(removed)} unmodified bundled skill(s).")
        return 0
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


def opt_in(ctx: Context[SkillsOptIn]) -> int:
    from hermes.tools.knowledge.skills import ensure_bundled
    from hermes.tools.knowledge.skills.bundled import set_opt_out

    try:
        set_opt_out(ctx.home, False)
        print("Bundled-skill seeding is enabled.")
        if ctx.args.sync:
            result = ensure_bundled(ctx.home, config=_config(ctx), environ=ctx.environ)
            print(f"Re-seeded {len(result.copied)} bundled skill(s).")
        return 0
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


def reset(ctx: Context[SkillsReset]) -> int:
    from hermes.tools.knowledge.skills import ensure_bundled

    args = ctx.args
    try:
        bundled = _bundled(ctx)
        if args.restore:
            if not args.yes and not _confirm(f"Replace the current copy of {args.name} with the bundled version?"):
                print("Cancelled.")
                return 1
            target = bundled.restore(args.name, replace=True)
            print(f"Restored {args.name} at {target}")
        else:
            bundled.reset(args.name)
            ensure_bundled(ctx.home, config=_config(ctx), environ=ctx.environ)
            print(f"Cleared manifest entry for {args.name!r}.")
        return 0
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1


def repair_official(ctx: Context[SkillsRepair]) -> int:
    from hermes.tools.knowledge.skills import SkillSettings, optional

    args = ctx.args
    if args.restore and not args.yes and not _confirm(
            f"Back up matching copies and restore {args.name!r} from the official source?"):
        print("Cancelled.")
        return 1
    try:
        settings = SkillSettings.parse(ctx.home, _config(ctx), ctx.environ)
        results = optional.repair(ctx.home, settings, args.name, restore=args.restore)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    for status, label in [("restored", "Restored"), ("backfilled", "Backfilled provenance")]:
        if names := [r.name for r in results if r.status == status]:
            print(f"{label}: {', '.join(names)}")
    for result in results:
        for path in result.backups:
            print(f"Backup at {path}")
    if all(r.status in ("tracked", "skipped") for r in results):
        print("No matching skill needed a provenance change.")
    return 0
