"""`hermes worktree` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('worktree',),
      help='Audit and reclaim accumulated git worktrees and merged branches',
      description='Audit, reclaim and restore the .worktrees/ trees Hermes sessions accumulate. Idle trees with uncommitted changes or unpushed commits are archived to refs/hermes/archive/<tree> before removal (worktrees.archive_dirty); `restore` brings one back. In-use trees are never touched. See: https://hermes-agent.nousresearch.com/docs/user-guide/git-worktrees',
      arguments=(
        S(dest='worktree_action'),
    )),
    C(('worktree', 'list'),
      aliases=('ls', 'audit'),
      help='Classify every tree: age, size, verdict, reason (default action)',
      arguments=(
        A('--repo', help='Repo root (default: current repo)'),
        A('--json', action='store_true', help='Machine-readable audit output (trees, external trees, branches)'),
        A('--older-than', type=float, help='Treat reapable trees younger than DAYS as keep', metavar='DAYS'),
    )),
    C(('worktree', 'prune'),
      help='Remove safe trees and delete fully-merged local branches',
      arguments=(
        A('--repo', help='Repo root (default: current repo)'),
        A('--json', action='store_true', help='Machine-readable result (actions taken/planned, preserved trees)'),
        A('--older-than', type=float, help='Only reap trees idle for at least DAYS days (safety gates still apply)', metavar='DAYS'),
        A('--dry-run', action='store_true', help='Show the plan without changing anything'),
        A('--trees-only', action='store_true', help='Only remove worktrees; leave local branches alone'),
        A('--branches-only', action='store_true', help='Only delete merged local branches; leave worktrees alone'),
    )),
    C(('worktree', 'restore'),
      help='Recreate an archived worktree (tracked, staged and untracked files)',
      arguments=(
        A('name', help='Archive name or tree name (see `hermes worktree list`)'),
        A('--path', help='Restore here instead of the original path'),
        A('--repo', help='Repo root (default: current repo)'),
    )),
)
