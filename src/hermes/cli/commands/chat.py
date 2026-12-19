"""`hermes chat` and a bare `hermes`: talk to the agent, in the terminal UI, the classic prompt (`--cli`) or
for one query."""

import os
import sys
from typing import TYPE_CHECKING

import hermes.plugins as plugins
from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context
    from hermes.cli.repl.stream_json import Stream


def main(ctx: Context) -> int:
    if getattr(ctx.args, "output_format", None) == "stream-json":
        from hermes.cli.repl import stream_json

        return stream_json.run(ctx, _chat)
    return _chat(ctx)


def _chat(ctx: Context, stream: Stream | None = None) -> int:
    from hermes.cli.commands import tui
    from hermes.cli.repl import directory

    if getattr(ctx.args, "oneshot", False) is not True and not ctx.ignores_user_config \
            and (code := _first_run(ctx)) is not None:  # `-z` goes straight to its query, as main
        return 1 if stream else code
    if getattr(ctx.args, "create_if_missing", False) and getattr(ctx.args, "continue_last", None) is True:
        print("--create-if-missing requires a session name: `-c <name> --create-if-missing`", file=sys.stderr)
    in_ui = stream is None and tui.interactive(ctx)
    if getattr(ctx.args, "run_budget", None) is not None:   # refused before anything is written to the profile
        # The agent has no wall-clock budget yet (agent.run_budget_seconds); the terminal UI names the bare flag.
        command = "hermes chat" if not in_ui and ctx.invocation.command_word == "chat" else "hermes"
        raise NotBuilt(f"{command} --run-budget")
    # Before the first turn: the catalog's default plugins the profile never had, then enabled plugins' packages
    # this build has not prepared (a profile with no plugins never imports the plugin host for it).
    if not ctx.ignores_user_config:
        plugins.enable_defaults_at_start(ctx.home, ctx.environ)
    if not ctx.ignores_user_config and plugins.has_any(ctx.home):
        plugins.prepare_at_start(ctx.home, ctx.environ)
    if in_ui:
        return tui.main(ctx)
    if in_dir := getattr(ctx.args, "in_dir", None):
        if not directory.enter(in_dir):
            if stream:
                stream.error = f"Cannot enter --in directory: {in_dir}"
            return 1
        if ctx.environ.get("TERMINAL_CWD"):
            ctx = ctx._replace(environ={**ctx.environ, "TERMINAL_CWD": os.getcwd()})
    from hermes.cli.repl.conversation import Conversation
    from hermes.cli.repl.launch import Mode, QueryError, parse

    try:
        launch = parse(ctx)
    except QueryError as error:
        print(f"Error: {error}", file=sys.stderr)
        if stream:
            stream.error = str(error)
        return 2
    # An explicit resume takes priority over a scheduled cleanup of idle history.
    if not launch.options.ignore_user_config and not (launch.resume or launch.continue_name):
        from hermes.store.sweep import run_due

        run_due(ctx.home, ctx.environ)
    conversation = Conversation(ctx.home, ctx.environ, launch)
    if (refusal := conversation.refusal()) is not None:
        if stream:
            stream.error = refusal
        sys.stderr.write(refusal + "\n")
        return 1
    if getattr(ctx.args, "worktree", False) and not conversation.missing:
        try:
            conversation.environ = directory.isolate(ctx).environ
        except (OSError, ValueError) as error:
            if stream:
                stream.error = str(error)
            print(f"Failed to create the session worktree: {error}", file=sys.stderr)
            return 1
    if launch.mode is Mode.REPL:
        from hermes.cli.commands import hooks
        from hermes.cli.repl import app

        if not hooks.prompt(ctx):
            return 1
        return app.run(conversation, launch)
    from hermes.cli.repl import single

    return single.run(conversation, launch, stream)


def _first_run(ctx: Context) -> int | None:
    """No provider anywhere: `main`'s first-run offer of `hermes setup` (services' `first_run`)."""
    from types import SimpleNamespace

    from hermes.services.setup import first_run, setup

    if first_run.provider_configured(ctx.home, ctx.environ):
        return None
    plain = SimpleNamespace(section=None, portal=False, quick=False, reconfigure=False, reset=False,
                            non_interactive=False)
    return first_run.offer(ctx.home, ctx.environ, lambda: setup(ctx._replace(args=plain)))
