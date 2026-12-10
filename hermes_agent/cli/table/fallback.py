"""`hermes fallback` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('fallback',),
      help='Manage fallback providers (tried when the primary model fails)',
      description='Manage the fallback provider chain.  Fallback providers are tried in order when the primary model fails with rate-limit, overload, or connection errors.  See: https://hermes-agent.nousresearch.com/docs/user-guide/features/fallback-providers',
      arguments=(
        S(dest='fallback_command'),
    )),
    C(('fallback', 'list'),
      aliases=('ls',),
      help='Show the current fallback chain (default when no subcommand)'),
    C(('fallback', 'add'),
      help='Pick a provider + model (same picker as `hermes model`) and append to the chain'),
    C(('fallback', 'remove'),
      aliases=('rm',),
      help='Pick an entry to delete from the chain'),
    C(('fallback', 'clear'),
      help='Remove all fallback entries'),
    C(('fallback', 'check'),
      help='Check each fallback entry is usable, without starting an agent session (exit 1 if not)',
      arguments=(
        A('--live', action='store_true', help="Also send one minimal inference request per entry (on that entry's own provider/model)"),
        A('--json', action='store_true', help='Print the results as JSON'),
    )),
)
