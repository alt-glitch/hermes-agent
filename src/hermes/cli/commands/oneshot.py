"""`hermes -z PROMPT`: one conversation turn on the agent, only the reply on stdout.

A thin caller: the flags parsed once into the agent's options, then `hermes.agent`'s one-shot.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import SessionOptions, run_oneshot
from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.context import Context

# Flags that pick another launch (TUI, worktree, resumed session, profiler) around the one turn.
_OTHER_LAUNCH = {"tui": "--tui", "tui_native": "--native", "cli": "--cli", "tui_dev": "--dev",
                 "worktree": "--worktree", "in_dir": "--in", "no_restore_cwd": "--no-restore-cwd",
                 "cpu_profile": "--cpu-profile", "resume": "--resume", "continue_last": "--continue",
                 "skills": "--skills", "usage_file": "--usage-file", "yolo": "--yolo",
                 "accept_hooks": "--accept-hooks", "pass_session_id": "--pass-session-id",
                 "checkpoints": "--checkpoints", "ignore_rules": "--ignore-rules", "safe_mode": "--safe-mode"}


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
    return run_oneshot(args.oneshot, ctx.home, options, environ=ctx.environ, cwd=Path.cwd())


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())
