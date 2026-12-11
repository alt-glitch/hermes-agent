"""`hermes -z PROMPT`: one conversation turn on the agent, only the reply on stdout.

A thin caller: the flags parsed once into the agent's options, then `hermes.agent`'s one-shot.
"""

from pathlib import Path
from typing import TYPE_CHECKING

from hermes.agent import SessionOptions, run_oneshot
from hermes.agent.prompt import DEFAULT_IDENTITY, SEEDED_SOULS
from hermes.cli.context import NotBuilt
from hermes.cli.table import Root
from hermes.core.home import initialize

if TYPE_CHECKING:
    from hermes.cli.context import Context

def main(ctx: Context[Root]) -> int:
    args = ctx.args
    # Flags that pick another launch (TUI, worktree, resumed session, profiler) around the one turn. Flags
    # that shape the turn itself go to the agent, which refuses (exit 2) any it cannot honor yet.
    other = ((args.tui, "--tui"), (args.tui_native, "--native"), (args.cli, "--cli"), (args.tui_dev, "--dev"),
             (args.worktree, "--worktree"), (args.in_dir, "--in"), (args.no_restore_cwd, "--no-restore-cwd"),
             (args.cpu_profile, "--cpu-profile"), (args.resume, "--resume"), (args.continue_last, "--continue"))
    unbuilt = next((flag for given, flag in other if given), None)
    if unbuilt:
        raise NotBuilt(f"hermes -z {unbuilt}")
    if not args.oneshot:   # entry routes here only when `-z` has text
        return 2
    safe = args.safe_mode
    options = SessionOptions(
        model=args.model, provider=args.provider, reasoning=args.reasoning, toolsets=_split(args.toolsets),
        skills=tuple(name for value in args.skills or () for name in _split(value) or ()),
        usage_file=args.usage_file, yolo=args.yolo, accept_hooks=args.accept_hooks,
        pass_session_id=args.pass_session_id, checkpoints=args.checkpoints,
        ignore_user_config=ctx.ignores_user_config, ignore_rules=safe or args.ignore_rules)
    initialize(ctx.home.path, DEFAULT_IDENTITY, seeded=SEEDED_SOULS)
    from hermes.cli.gateway_demand import ensure_behind

    ensure_behind(ctx.home, ctx.environ)   # main's `-z` ensures its gateway before the turn
    return run_oneshot(args.oneshot, ctx.home, options, environ=ctx.environ, cwd=Path.cwd())


def _split(value: str | None) -> tuple[str, ...] | None:
    return None if value is None else tuple(part.strip() for part in value.split(",") if part.strip())
