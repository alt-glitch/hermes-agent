"""`hermes setup`: the services' wizard, with the profile's shared-metrics recorder (a finished flow
counts as `hermes.setup.completed`, and an answer to the sharing question reconciles its window)."""

from typing import TYPE_CHECKING

from hermes.agent.census import recorder
from hermes.services.setup import commands

if TYPE_CHECKING:
    from hermes.cli.context import Context


def main(ctx: Context) -> int:
    metrics = recorder(ctx.home, ctx.environ)
    try:
        return commands.setup(ctx, metrics)
    finally:
        metrics.close()
