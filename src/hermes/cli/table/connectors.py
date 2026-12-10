"""`hermes connectors`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('connectors',),
      help='Manage hosted app connectors and their accounts',
      description='List, connect, rename and remove the app accounts Hermes uses through Nous Portal.',
      arguments=(
        S(dest='connectors_action'),
    )),
    C(('connectors', 'list'),
      aliases=('ls',),
      help='Show every connector and whether it is connected'),
    C(('connectors', 'accounts'),
      help='Show connected accounts',
      arguments=(
        A('app', nargs='?', help='Only show accounts of this app'),
        A('--all', action='store_true', help='Also show retired accounts'),
    )),
    C(('connectors', 'connect'),
      help='Connect an app account in your browser',
      arguments=(
        A('app', help='App to connect, for example gmail'),
        A('--alias', help='Name for a new account (for example work); with --reconnect, the name or label to repair'),
        A('--reconnect', action='store_true', help='Repair an account that stopped working'),
        A('--force', action='store_true', help='With --reconnect, sign in again even if the account is connected'),
    )),
    C(('connectors', 'rename'),
      help='Rename an account',
      arguments=(
        A('app', help='App the account belongs to'),
        A('name', help='Current name or label of the account'),
        A('--to', required=True, help='New name for the account'),
    )),
    C(('connectors', 'disconnect'),
      help='Remove an account',
      arguments=(
        A('app', help='App the account belongs to'),
        A('--alias', help='Name or label of the account to remove'),
        A('--yes', '-y', action='store_true', help='Skip the confirmation prompt'),
    )),
)
