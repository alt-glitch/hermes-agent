"""A command group typed without a subcommand (`hermes project`): its help page, exit 0, as `main`'s
argparse groups that print their parser's help. `usage_error` is the same page with exit 2, for the groups
whose bare form `main` treats as a usage error (`hermes browser`)."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context


def main(ctx: Context) -> int:
    from hermes.cli.entry import placeholders
    from hermes.cli.parser import Builder, node

    path = ctx.invocation.command_path
    builder = Builder(lambda: placeholders(ctx.home, ctx.environ))
    builder.parser(node(path), "hermes " + " ".join(path)).print_help()
    return 0


def usage_error(ctx: Context) -> int:
    main(ctx)
    return 2
