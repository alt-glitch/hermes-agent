"""`hermes completion [bash|zsh|fish]`: the shell completion script for the command table."""

from __future__ import annotations

from typing import TYPE_CHECKING

from hermes.cli import completion

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.table.completion import Completion


def main(ctx: Context[Completion]) -> int:
    from hermes.cli.entry import placeholders

    text = completion.renderer(lambda: placeholders(ctx.home, ctx.environ))
    print(completion.SHELLS.get(ctx.args.shell, completion.bash)(completion.commands(text)))
    return 0
