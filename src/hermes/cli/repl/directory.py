"""Working directories shared by the two chat launchers."""

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.cli.context import Context


def enter(in_dir: str) -> bool:
    """Enter --in before resolving workspace-scoped session names."""
    target = os.path.abspath(os.path.expanduser(in_dir))
    if not os.path.isdir(target):
        print(f"Error: --in directory not found: {in_dir}")
        return False
    try:
        os.chdir(target)
    except OSError as error:
        print(f"Error: cannot enter --in directory {in_dir}: {error}")
        return False
    return True


def pinned(args: object) -> bool:
    """An explicit directory choice overrides a resumed session's recorded directory."""
    return any(getattr(args, name, None) for name in ("in_dir", "worktree", "no_restore_cwd"))


def isolate(ctx: Context) -> Context:
    """Enter a fresh checkout after session lookup and before any tool or model is started."""
    from hermes.core.worktrees import chat

    tree = chat(ctx.environ, Path.cwd())
    os.chdir(tree)
    print(f"Worktree retained for this session: {tree}", file=sys.stderr)
    return ctx._replace(environ={**ctx.environ, "TERMINAL_CWD": str(tree)})
