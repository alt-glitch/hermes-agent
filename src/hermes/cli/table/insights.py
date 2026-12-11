"""`hermes insights`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('insights',),
      handler='hermes.services.insights:insights_command',
      config_free=True,
      help='Show usage insights and analytics',
      description='Analyze session history to show token usage, costs, tool patterns, and activity trends',
      arguments=(
        A('--days', default=30, type=int, help='Number of days to analyze (default: 30)'),
        A('--source', help='Filter by platform (cli, telegram, discord, etc.)'),
    )),
)
