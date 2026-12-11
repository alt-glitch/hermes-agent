"""`hermes dump`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C

NODES = (
    C(('dump',),
      handler='hermes.cli.commands.dump:main',
      config_free=True,
      help='Dump setup summary for support/debugging',
      description='Output a compact, plain-text summary of your Hermes setup that can be copy-pasted into Discord/GitHub for support context',
      arguments=(
        A('--show-keys', action='store_true', help='Show redacted API key prefixes (first/last 4 chars) instead of just set/not set'),
    )),
)
