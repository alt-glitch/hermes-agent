"""Report known dependency advisories for an installation. Bare `hermes security` runs the audit with its
defaults, as `main`'s `cmd_security` does."""

import sys
from typing import TYPE_CHECKING

from hermes.cli.table.security import Audit
from hermes.services import security

if TYPE_CHECKING:
    from hermes.cli.context import Context


def bare(ctx: Context[object]) -> int:
    return _audit(ctx, Audit.defaults())


def audit(ctx: Context[Audit]) -> int:
    return _audit(ctx, ctx.args)


def _audit(ctx: Context[object], args: Audit) -> int:
    try:
        installed = list(security.discover(ctx.home.path, skip_venv=args.skip_venv,
                                          skip_plugins=args.skip_plugins, skip_mcp=args.skip_mcp))
        report = security.audit(installed, ctx.environ)
    except (ValueError, OSError) as error:
        print(f"audit failed: {error}", file=sys.stderr)
        return 2
    print(report.render(structured=args.json))
    return int(report.fails(args.fail_on))
