"""`hermes fallback check`: the fallback service's readiness check, told which providers left core for a plugin
(the table `hermes auth` keeps)."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.fallback import Check


def check(ctx: Context[Check]) -> int:
    from hermes.cli.commands.auth.status import left_core_hint
    from hermes.services.fallback.check import run

    return run(ctx.home, ctx.environ, live=bool(ctx.args.live), as_json=bool(ctx.args.json),
               left_core=left_core_hint, say=print)
