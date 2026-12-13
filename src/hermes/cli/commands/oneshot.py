"""`hermes -z PROMPT`: one conversation turn on the agent, only the reply on stdout.

A thin caller: the flags parsed once into the agent's options, then `hermes.agent`'s one-shot.
"""

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import SessionOptions, run_oneshot
from hermes.agent.census import recorder
from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
from hermes.cli.context import NotBuilt
from hermes.core.home import initialize

if TYPE_CHECKING:
    from hermes.cli.context import Context

# Flags that pick another launch (TUI, worktree, resumed session) around the one turn. Flags
# that shape the turn itself go to the agent, which refuses (exit 2) any it cannot honor yet.
_OTHER_LAUNCH = {"tui": "--tui", "tui_native": "--native", "cli": "--cli", "tui_dev": "--dev",
                 "worktree": "--worktree", "in_dir": "--in", "no_restore_cwd": "--no-restore-cwd",
                 "resume": "--resume", "continue_last": "--continue"}


def main(ctx: Context) -> int:
    args = ctx.args
    unbuilt = next((flag for dest, flag in _OTHER_LAUNCH.items() if getattr(args, dest, None)), None)
    if unbuilt:
        raise NotBuilt(f"hermes -z {unbuilt}")
    safe = bool(args.safe_mode)
    options = SessionOptions(
        model=args.model, provider=args.provider, reasoning=args.reasoning, toolsets=_split(args.toolsets),
        skills=tuple(name for value in args.skills or () for name in _split(value) or ()),
        usage_file=args.usage_file, yolo=bool(args.yolo), accept_hooks=bool(args.accept_hooks),
        pass_session_id=bool(args.pass_session_id), checkpoints=bool(args.checkpoints),
        ignore_user_config=safe or bool(args.ignore_user_config) or ctx.environ.get("HERMES_IGNORE_USER_CONFIG") == "1",
        ignore_rules=safe or bool(args.ignore_rules))
    initialize(ctx.home.path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    from hermes.cli.gateway_demand import ensure_behind

    ensure_behind(ctx.home, ctx.environ)   # main's `-z` ensures its gateway before the turn
    metrics = recorder(ctx.home, ctx.environ)
    try:
        return run_oneshot(args.oneshot, ctx.home, replace(options, metrics=metrics), environ=ctx.environ,
                           cwd=Path.cwd())
    finally:
        metrics.close()


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())
