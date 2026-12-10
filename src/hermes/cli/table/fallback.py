"""`hermes fallback`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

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
