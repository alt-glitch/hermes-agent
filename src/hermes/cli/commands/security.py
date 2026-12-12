"""Report known dependency advisories for an installation."""

import sys

from hermes.cli.context import Context
from hermes.services import security


def audit(ctx: Context) -> int:
    args = ctx.args
    try:
        installed = list(security.discover(ctx.home.path, skip_venv=args.skip_venv,
                                          skip_plugins=args.skip_plugins, skip_mcp=args.skip_mcp))
        report = security.audit(installed, ctx.environ)
    except (ValueError, OSError) as error:
        print(f"audit failed: {error}", file=sys.stderr)
        return 2
    print(report.render(structured=args.json))
    return int(report.fails(args.fail_on))
