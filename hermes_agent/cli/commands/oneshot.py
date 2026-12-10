"""`hermes -z PROMPT`: one conversation turn on the new agent, only the reply on stdout.

Until the `core` lead's `hermes_agent.agent.oneshot` exists, importing this module fails on that
name and the entry hands `-z` to the old code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from hermes_agent.agent.oneshot import run
from hermes_agent.agent.types import OneshotOptions
from hermes_agent.cli.context import Decline

if TYPE_CHECKING:
    from hermes_agent.cli.context import Context

# Flags that pick another launch (TUI, worktree, resumed session, profiler): the old code's for now.
_OTHER_LAUNCH = ("tui", "tui_native", "cli", "tui_dev", "worktree", "in_dir", "no_restore_cwd", "cpu_profile",
                 "resume", "continue_last")


def main(ctx: Context) -> int:
    args = ctx.args
    if any(getattr(args, dest, None) for dest in _OTHER_LAUNCH):
        raise Decline
    safe = bool(args.safe_mode)
    options = OneshotOptions(
        model=args.model, provider=args.provider, reasoning=args.reasoning, toolsets=args.toolsets,
        skills=tuple(args.skills or ()), usage_file=args.usage_file, yolo=bool(args.yolo),
        accept_hooks=bool(args.accept_hooks), pass_session_id=bool(args.pass_session_id),
        checkpoints=bool(args.checkpoints), safe_mode=safe,
        ignore_user_config=safe or bool(args.ignore_user_config) or ctx.environ.get("HERMES_IGNORE_USER_CONFIG") == "1",
        ignore_rules=safe or bool(args.ignore_rules))
    return run(args.oneshot, ctx.home, options)
