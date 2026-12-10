"""`hermes -z PROMPT`: one conversation turn on the new agent, only the reply on stdout."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import OneshotOptions, run_oneshot
from hermes.cli.context import Decline

if TYPE_CHECKING:
    from hermes.cli.context import Context

# Flags that pick another launch (TUI, worktree, resumed session, profiler): the old code's for now.
_OTHER_LAUNCH = ("tui", "tui_native", "cli", "tui_dev", "worktree", "in_dir", "no_restore_cwd", "cpu_profile",
                 "resume", "continue_last")


def main(ctx: Context) -> int:
    args = ctx.args
    if any(getattr(args, dest, None) for dest in _OTHER_LAUNCH):
        raise Decline
    safe = bool(args.safe_mode)
    options = OneshotOptions(
        model=args.model, provider=args.provider, reasoning=args.reasoning, toolsets=_split(args.toolsets),
        skills=tuple(name for value in args.skills or () for name in _split(value) or ()), usage_file=args.usage_file, yolo=bool(args.yolo),
        accept_hooks=bool(args.accept_hooks), pass_session_id=bool(args.pass_session_id),
        checkpoints=bool(args.checkpoints),
        ignore_user_config=safe or bool(args.ignore_user_config) or ctx.environ.get("HERMES_IGNORE_USER_CONFIG") == "1",
        ignore_rules=safe or bool(args.ignore_rules))
    return run_oneshot(args.oneshot, ctx.home, options, environ=ctx.environ, cwd=Path.cwd())


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())
