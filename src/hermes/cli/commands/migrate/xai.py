"""`hermes migrate xai [--apply] [--no-backup]`: list, then optionally rewrite, retired xAI model slots."""

import sys
from typing import TYPE_CHECKING

from hermes.cli.commands.config import effective
from hermes.cli.commands.migrate.paint import BOLD, CYAN, DIM, GREEN, RED, YELLOW, Paint, painter
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.services.migrate import xai

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.migrate import Xai


def run(ctx: Context[Xai]) -> int:
    paint = painter(ctx.environ)
    issues = xai.scan(effective.config(ctx, "hermes migrate xai").to_dict())
    print()
    print(paint(f"◆ xAI Model Retirement Migration ({xai.RETIREMENT_DATE})", CYAN, BOLD))
    print()
    if not issues:
        print(f"  {paint('✓', GREEN)} No retired xAI models in config — nothing to migrate.")
        return 0
    print(f"  Found {len(issues)} retired xAI model reference(s):")
    print()
    for issue in issues:
        print(f"    {paint('⚠', YELLOW)} {issue.describe()}")
    print()
    print(f"    {paint('→', CYAN)} Migration guide: {xai.MIGRATION_GUIDE_URL}")
    print()
    store = ConfigStore(ctx.home.path)
    if not ctx.args.apply:
        print(paint("Dry-run mode — no changes written.", DIM))
        print(paint("Re-run with `hermes migrate xai --apply` to rewrite "
                    f"{store.config_path} in-place (backup created automatically).", DIM))
        return 0
    if ctx.ignores_user_config or not store.config_path.is_file():
        return _fail(paint, f"Could not locate config.yaml (looked at: {store.config_path})")
    try:
        applied = xai.apply(store, issues, backup=not ctx.args.no_backup)
    except (OSError, Unreadable, ValueError) as error:
        return _fail(paint, f"Migration failed: {error}")
    if not applied.resolved:
        print(f"  {paint('⚠', YELLOW)} No changes written.")
        return 0
    if applied.backup is not None:
        print(f"  {paint('✓', GREEN)} Backup: {applied.backup}")
    print(f"  {paint('✓', GREEN)} Updated {len(applied.resolved)} slot(s) in {store.config_path}")
    print()
    print(paint("Run `hermes doctor` to confirm no retired xAI models remain.", DIM))
    return 0


def _fail(paint: Paint, message: str) -> int:
    print(f"  {paint('✗', RED)} {message}", file=sys.stderr)
    return 1
