"""`hermes dump`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Dump(Args):
    show_keys: Annotated[bool, A('--show-keys', action='store_true', help='Show redacted API key prefixes (first/last 4 chars) instead of just set/not set')]


NODES = (
    C(('dump',),
      handler='hermes.cli.commands.dump:main',
      config_free=True,
      help='Dump setup summary for support/debugging',
      description='Output a compact, plain-text summary of your Hermes setup that can be copy-pasted into Discord/GitHub for support context',
      arguments=Dump),
)
