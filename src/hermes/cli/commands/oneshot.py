"""`hermes -z PROMPT`: one conversation turn on the agent, only the reply on stdout.

A thin caller: the flags parsed once into the agent's options, then `hermes.agent`'s one-shot.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent.oneshot import OneshotOptions, run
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
    if unbuilt is None and ctx.ignores_user_config:
        unbuilt = "--ignore-user-config"
    if unbuilt:
        raise NotBuilt(f"hermes -z {unbuilt}")
    options = OneshotOptions(cwd=Path.cwd(), model=args.model, provider=args.provider, reasoning=args.reasoning,
                             toolsets=_split(args.toolsets), environ=ctx.environ)
    return run(args.oneshot, ctx.home, options)


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())
