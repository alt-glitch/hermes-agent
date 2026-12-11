"""`hermes chat` and a bare `hermes`: talk to the agent, in the terminal UI, the classic prompt (`--cli`) or
for one query."""

import sys
from typing import TYPE_CHECKING

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context


def main(ctx: Context) -> int:
    from hermes.cli.commands import tui

    if getattr(ctx.args, "oneshot", False) is not True and not ctx.ignores_user_config \
            and (code := _first_run(ctx)) is not None:  # `-z` goes straight to its query, as main
        return code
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


def _first_run(ctx: Context) -> int | None:
    """No provider anywhere: `main`'s first-run offer of `hermes setup` (services' `first_run`)."""
    from types import SimpleNamespace

    from hermes.services.setup import first_run, setup

    if first_run.provider_configured(ctx.home, ctx.environ):
        return None
    plain = SimpleNamespace(section=None, portal=False, quick=False, reconfigure=False, reset=False,
                            non_interactive=False)
    return first_run.offer(ctx.home, ctx.environ, lambda: setup(ctx._replace(args=plain)))
