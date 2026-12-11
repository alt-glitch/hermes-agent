"""`hermes chat` and a bare `hermes`: talk to the agent, in the REPL or for one query."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context


def main(ctx: Context) -> int:
    from hermes.cli.commands import tui

    if tui.wanted(ctx):
        return tui.main(ctx)
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.launch import Mode, parse

    launch = parse(ctx)
    if launch.create_if_missing and isinstance(launch.continue_name, str):
        raise NotBuilt("hermes chat --continue NAME --create-if-missing")
    conversation = Conversation(ctx.home, ctx.environ, launch)
    if (refusal := conversation.refusal()) is not None:
        sys.stderr.write(refusal + "\n")
        return 1
    if launch.mode is Mode.REPL:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise NotBuilt("hermes (the chat REPL) without a terminal")
        from hermes.cli.repl import app

        return app.run(conversation, launch)
    from hermes.cli.repl import single

    return single.run(conversation, launch)
