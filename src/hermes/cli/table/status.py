"""`hermes status`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C


class Status(Args):
    full: Annotated[bool, A('--full', '--all', action='store_true', help='Show every section (keys redacted) instead of the one-screen summary')]
    deep: Annotated[bool, A('--deep', action='store_true', help='Run deep checks (implies --full; may take longer)')]


NODES = (
    C(('status',),
      config_free=True,
      handler='hermes.cli.commands.status:main',
      help='Show status of all components',
      description='Display status of Hermes Agent components',
      arguments=Status),
)
