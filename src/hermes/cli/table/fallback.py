"""`hermes fallback`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers


class Check(Args):
    live: Annotated[bool, A('--live', action='store_true', help="Also send one minimal inference request per entry (on that entry's own provider/model)")]
    json: Annotated[bool, A('--json', action='store_true', help='Print the results as JSON')]


_fallback = handlers('hermes.cli.commands.fallback')

NODES = (
    C(('fallback',),
      handler=_fallback('show'),
      help='Manage fallback providers (tried when the primary model fails)',
      description='Manage the fallback provider chain.  Fallback providers are tried in order when the primary model fails with rate-limit, overload, or connection errors.  See: https://hermes-agent.nousresearch.com/docs/user-guide/features/fallback-providers',
      arguments=(
        S(dest='fallback_command'),
    )),
    C(('fallback', 'list'),
      handler=_fallback('show'),
      aliases=('ls',),
      help='Show the current fallback chain (default when no subcommand)'),
    C(('fallback', 'add'),
      handler=_fallback('add'),
      help='Pick a provider + model (same picker as `hermes model`) and append to the chain'),
    C(('fallback', 'remove'),
      handler=_fallback('remove'),
      aliases=('rm',),
      help='Pick an entry to delete from the chain'),
    C(('fallback', 'clear'),
      handler=_fallback('clear'),
      help='Remove all fallback entries'),
    C(('fallback', 'check'),
      handler='hermes.cli.commands.fallback.check:check',
      help='Check each fallback entry is usable, without starting an agent session (exit 1 if not)',
      arguments=Check),
)
