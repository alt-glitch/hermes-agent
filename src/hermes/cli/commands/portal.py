"""`hermes portal`: the human-readable entry point for Nous Portal (`main`'s `hermes_cli/portal_cli.py`).

Bare and `login`: the one-shot Portal setup `hermes setup --portal` runs (sign in, pick a Nous model, offer the
Tool Gateway), here even without a terminal, as `main` runs it. `open`: the subscription page in the default
browser. `info` (and its old name `status`) and `tools` read the account's Tool Gateway entitlement from Nous,
which this build does not fetch yet: they refuse with `NotBuilt` instead of showing a routing they cannot know.
"""

import webbrowser
from typing import TYPE_CHECKING

from hermes.agent.census import recorder
from hermes.cli.context import NotBuilt
from hermes.services.setup import commands
from hermes.services.setup.wizard import Request

if TYPE_CHECKING:
    from hermes.cli.context import Context

SUBSCRIPTION_URL = "https://portal.nousresearch.com/manage-subscription"


def login(ctx: Context[object]) -> int:
    metrics = recorder(ctx.home, ctx.environ)
    try:
        wizard = commands.start(ctx.home.path, ctx.environ, Request.PORTAL, interactive=True, cli=True,
                                metrics=metrics)
        return commands.terminal.run(wizard, commands.terminal_sign_in(ctx.home.path, ctx.environ)).code
    except (KeyboardInterrupt, EOFError):
        print()
        print("Portal setup cancelled.")
        return 1
    finally:
        metrics.close()


def open_page(ctx: Context[object]) -> int:
    del ctx
    print(f"Opening {SUBSCRIPTION_URL}")
    try:
        opened = webbrowser.open(SUBSCRIPTION_URL)
    except webbrowser.Error:
        opened = False
    if opened:
        return 0
    print()
    print("Could not launch a browser. Visit the URL above manually.")
    return 1


def info(ctx: Context[object]) -> int:
    del ctx
    raise NotBuilt("hermes portal info (the account's Tool Gateway entitlement)")


def tools(ctx: Context[object]) -> int:
    del ctx
    raise NotBuilt("hermes portal tools (the account's Tool Gateway entitlement)")
