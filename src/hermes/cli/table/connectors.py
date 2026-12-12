"""`hermes connectors`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Accounts(Args):
    app: Annotated[str | None, A('app', nargs='?', help='Only show accounts of this app')]
    all: Annotated[bool, A('--all', action='store_true', help='Also show retired accounts')]


class Connect(Args):
    app: Annotated[str, A('app', help='App to connect, for example gmail')]
    alias: Annotated[str | None, A('--alias', help='Name for a new account (for example work); with --reconnect, the name or label to repair')]
    reconnect: Annotated[bool, A('--reconnect', action='store_true', help='Repair an account that stopped working')]
    force: Annotated[bool, A('--force', action='store_true', help='With --reconnect, sign in again even if the account is connected')]


class Rename(Args):
    app: Annotated[str, A('app', help='App the account belongs to')]
    name: Annotated[str, A('name', help='Current name or label of the account')]
    to: Annotated[str, A('--to', required=True, help='New name for the account')]


class Disconnect(Args):
    app: Annotated[str, A('app', help='App the account belongs to')]
    alias: Annotated[str | None, A('--alias', help='Name or label of the account to remove')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='Skip the confirmation prompt')]

NODES = (
    C(('connectors',),
      help='Manage hosted app connectors and their accounts',
      description='List, connect, rename and remove the app accounts Hermes uses through Nous Portal.',
      handler='hermes.cli.commands.connectors:list_apps',
      arguments=(
        S(dest='connectors_action'),
    )),
    C(('connectors', 'list'),
      aliases=('ls',),
      help='Show every connector and whether it is connected',
      handler='hermes.cli.commands.connectors:list_apps'),
    C(('connectors', 'accounts'),
      help='Show connected accounts',
      handler='hermes.cli.commands.connectors:accounts',
      arguments=Accounts),
    C(('connectors', 'connect'),
      help='Connect an app account in your browser',
      handler='hermes.cli.commands.connectors:connect',
      arguments=Connect),
    C(('connectors', 'rename'),
      help='Rename an account',
      handler='hermes.cli.commands.connectors:rename',
      arguments=Rename),
    C(('connectors', 'disconnect'),
      help='Remove an account',
      handler='hermes.cli.commands.connectors:disconnect',
      arguments=Disconnect),
)
