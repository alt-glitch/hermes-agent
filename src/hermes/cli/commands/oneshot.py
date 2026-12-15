"""`hermes -z PROMPT`: one conversation turn on the agent, only the reply on stdout.

A thin caller: the flags parsed once into the agent's options, the stored conversation `--resume` /
`--continue` names, then `hermes.agent`'s one-shot.
"""

import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import hermes.plugins as plugins
from hermes.agent import SessionOptions, run_oneshot
from hermes.agent.census import recorder
from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
from hermes.cli.repl import directory
from hermes.cli.repl.launch import Launch, Mode, Options, Target, resolve
from hermes.core.home import initialize

if TYPE_CHECKING:
    from hermes.cli.context import Context

# Options a one-shot turn cannot take, and where each lives instead: `main`'s gateway chat refuses them
# (exit 2) rather than drop them (`hermes_cli/gateway_chat.py` `_UNSUPPORTED`, `_RELOCATED`).
_REFUSED = {"image": ("--image", "`hermes --tui` or the Desktop app to attach the image"),
            "worktree": ("--worktree", "`hermes --tui -w`"),
            "no_restore_cwd": ("--no-restore-cwd", "`--in <dir>` (the gateway keeps the session's frozen cwd)"),
            "run_budget": ("--run-budget", "`agent.run_budget_seconds` in config.yaml"),
            "verbose": ("--verbose", "`hermes logs --follow`, or `hermes chat --tui -v`")}


def main(ctx: Context) -> int:
    args = ctx.args
    refused = [(flag, where) for dest, (flag, where) in _REFUSED.items() if getattr(args, dest, None)]
    if refused:
        sys.stderr.write(f"Error: Unsupported gateway CLI options: {', '.join(flag for flag, _ in refused)}. "
                         "No local fallback or policy changes were made."
                         + "".join(f"\n  {flag}: use {where}" for flag, where in refused) + "\n")
        return 2
    if (in_dir := getattr(args, "in_dir", None)) and not directory.enter(in_dir):
        return 1
    safe = bool(args.safe_mode)
    options = SessionOptions(
        model=args.model, provider=args.provider, base_url=getattr(args, "base_url", None),
        api_key=getattr(args, "api_key", None), reasoning=args.reasoning, toolsets=_split(args.toolsets),
        skills=tuple(name for value in args.skills or () for name in _split(value) or ()),
        usage_file=args.usage_file, yolo=bool(args.yolo), accept_hooks=bool(args.accept_hooks),
        pass_session_id=bool(args.pass_session_id), checkpoints=bool(args.checkpoints),
        ignore_user_config=safe or bool(args.ignore_user_config) or ctx.environ.get("HERMES_IGNORE_USER_CONFIG") == "1",
        ignore_rules=safe or bool(args.ignore_rules))
    initialize(ctx.home.path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    target = _resumed(ctx)
    if target is False:
        return 1
    resume, reserved = target
    from hermes.cli.gateway_demand import ensure_behind

    # Before the turn: the catalog's default plugins the profile never had, then enabled plugins' packages this
    # build has not prepared.
    if not options.ignore_user_config:
        plugins.enable_defaults_at_start(ctx.home, ctx.environ)
    if not options.ignore_user_config and plugins.has_any(ctx.home):
        plugins.prepare_at_start(ctx.home, ctx.environ)
    ensure_behind(ctx.home, ctx.environ)   # main's `-z` ensures its gateway before the turn
    metrics = recorder(ctx.home, ctx.environ)
    try:
        return run_oneshot(args.oneshot, ctx.home, replace(options, metrics=metrics), environ=ctx.environ,
                           cwd=Path.cwd(), resume=resume, reserved=reserved)
    finally:
        metrics.close()


def _resumed(ctx: Context) -> tuple[str | None, str | None] | Literal[False]:
    """The stored conversation `--resume` / `--continue` names for this one turn, or the row reserved for
    that title which no turn has filled yet (both None: a new one), or
    False after saying why there is none, in `main`'s words: an exact id first, then a title; a bare `-c`
    or `--resume latest` the newest chat of this workspace, else anywhere."""
    args = ctx.args
    resume, named = getattr(args, "resume", None), getattr(args, "continue_last", None)
    if not resume and not named:
        return None, None
    found = resolve(ctx.home.path, Launch(mode=Mode.SINGLE, query=None, resume=resume, continue_name=named or False,
                                          create_if_missing=False, options=Options()), Path.cwd())
    if found.target is Target.FOUND:
        return (None, found.session_id) if found.reserved else (found.session_id, None)
    if found.target is Target.NO_PREVIOUS:
        sys.stderr.write("Error: No previous CLI session to continue. Start a new one with `hermes`, or list "
                         "sessions with `hermes sessions list`.\n")
        return False
    sys.stderr.write(f"Error: No session found matching '{found.asked}'. Use 'hermes sessions list' to see available "
                     "sessions, or pass -c <name> --create-if-missing to start a new session with that title.\n")
    return False


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())
