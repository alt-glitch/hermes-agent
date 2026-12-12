"""`hermes worktree`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class List(Args):
    repo: Annotated[str | None, A('--repo', help='Repo root (default: current repo)')]
    json: Annotated[bool, A('--json', action='store_true', help='Machine-readable audit output (trees, external trees, branches)')]
    older_than: Annotated[float | None, A('--older-than', type=float, help='Treat reapable trees younger than DAYS as keep', metavar='DAYS')]


class Prune(Args):
    repo: Annotated[str | None, A('--repo', help='Repo root (default: current repo)')]
    json: Annotated[bool, A('--json', action='store_true', help='Machine-readable result (actions taken/planned, preserved trees)')]
    older_than: Annotated[float | None, A('--older-than', type=float, help='Only reap trees idle for at least DAYS days (safety gates still apply)', metavar='DAYS')]
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='Show the plan without changing anything')]
    trees_only: Annotated[bool, A('--trees-only', action='store_true', help='Only remove worktrees; leave local branches alone')]
    branches_only: Annotated[bool, A('--branches-only', action='store_true', help='Only delete merged local branches; leave worktrees alone')]


class Restore(Args):
    name: Annotated[str, A('name', help='Archive name or tree name (see `hermes worktree list`)')]
    path: Annotated[str | None, A('--path', help='Restore here instead of the original path')]
    repo: Annotated[str | None, A('--repo', help='Repo root (default: current repo)')]


NODES = (
    C(('worktree',),
      help='Audit and reclaim accumulated git worktrees and merged branches',
      description='Audit, reclaim and restore the .worktrees/ trees Hermes sessions accumulate. Idle trees with uncommitted changes or unpushed commits are archived to refs/hermes/archive/<tree> before removal (worktrees.archive_dirty); `restore` brings one back. In-use trees are never touched. See: https://hermes-agent.nousresearch.com/docs/user-guide/git-worktrees',
      handler='hermes.cli.commands.worktree:overview', arguments=(S(dest='worktree_action'),)),
    C(('worktree', 'list'),
      aliases=('ls', 'audit'),
      help='Classify every tree: age, size, verdict, reason (default action)',
      handler='hermes.cli.commands.worktree:listing', arguments=List),
    C(('worktree', 'prune'),
      help='Remove safe trees and delete fully-merged local branches',
      handler='hermes.cli.commands.worktree:prune', arguments=Prune),
    C(('worktree', 'restore'),
      help='Recreate an archived worktree (tracked, staged and untracked files)',
      handler='hermes.cli.commands.worktree:restore', arguments=Restore),
)
