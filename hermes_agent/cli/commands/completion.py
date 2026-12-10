"""`hermes completion [bash|zsh|fish]`: the shell completion script for the command table."""

from __future__ import annotations

from typing import TYPE_CHECKING

from hermes_agent.cli import completion

if TYPE_CHECKING:
    from hermes_agent.cli.context import Context


def main(ctx: Context) -> int:
    from hermes_agent.cli.entry import display_home

    text = completion.renderer(lambda: display_home(ctx.home.path, ctx.environ))
    print(completion.SHELLS.get(ctx.args.shell, completion.bash)(completion.commands(text)))
    return 0
