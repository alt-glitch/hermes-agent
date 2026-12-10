"""`hermes checkpoints` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('checkpoints',),
      help='Inspect / prune / clear ~/.hermes/checkpoints/',
      description='Manage the filesystem checkpoint store — the shadow git repo hermes uses to snapshot working directories before write_file/patch/terminal calls. Lets you see how much space checkpoints occupy, force a prune, or wipe the base.',
      arguments=(
        S(dest='checkpoints_command', metavar='COMMAND'),
    )),
    C(('checkpoints', 'status'),
      help='Show total size, project count, and per-project breakdown',
      arguments=(
        A('--limit', default=20, type=int, help='Max projects to list (default 20)'),
    )),
    C(('checkpoints', 'list'),
      help="Alias for 'status'",
      arguments=(
        A('--limit', default=20, type=int),
    )),
    C(('checkpoints', 'prune'),
      help='Delete orphan/stale checkpoints and GC the store',
      arguments=(
        A('--retention-days', default=7, type=int, help='Drop projects whose last_touch is older than N days (default 7)'),
        A('--max-size-mb', default=500, type=int, help='After orphan/stale prune, drop oldest commits per project until total size <= this (default 500)'),
        A('--keep-orphans', action='store_true', help='Skip deleting projects whose workdir no longer exists'),
        A('-f', '--force', action='store_true', help='Skip the orphan-deletion confirmation prompt'),
    )),
    C(('checkpoints', 'clear'),
      help='Delete the entire checkpoint base (all /rollback history)',
      arguments=(
        A('-f', '--force', action='store_true', help='Skip confirmation prompt'),
    )),
    C(('checkpoints', 'clear-legacy'),
      help='Delete only the legacy-<ts>/ archives from v1 migration',
      arguments=(
        A('-f', '--force', action='store_true', help='Skip confirmation prompt'),
    )),
)
