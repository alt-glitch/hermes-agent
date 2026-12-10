"""`hermes vault` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('vault',),
      help='Manage the local encrypted autofill vault (add/list/rm credentials)',
      description='Store login credentials in a locally encrypted vault. The agent sees handles and login identifiers (metadata); passwords are injected server-side by browser_vault on the exact origin they were saved for and never enter the conversation.',
      arguments=(
        S(dest='vault_action'),
    )),
    C(('vault', 'add'),
      help='Save a login, card or address ahead of time (optional: the agent asks you on the page when it needs one)',
      arguments=(
        A('--kind', choices=['login', 'payment', 'address'], help='Item kind (interactive prompt when omitted)'),
    )),
    C(('vault', 'list'),
      help='List vault items (metadata only, never values)'),
    C(('vault', 'rm'),
      help='Remove a vault item by handle',
      arguments=(
        A('handle', help='Item handle (see `hermes vault list`)'),
    )),
    C(('vault', 'sources'),
      help='Show detected password managers (1Password, Bitwarden); they are on automatically',
      groups=(False, ),
      arguments=(
        A('--disable', help='Stop using a detected manager: onepassword | bitwarden', metavar='NAME', mutex=1),
        A('--enable', help='Undo --disable', metavar='NAME', mutex=1),
    )),
    C(('vault', 'key'),
      help='Show where the local vault key is stored (vault.key file or OS keychain)',
      arguments=(
        S(dest='vault_key_action'),
    ),
      defaults={'to': None}),
    C(('vault', 'key', 'migrate'),
      help='Move the vault key to the OS keychain or back to vault.key (verified before the old copy is removed)',
      arguments=(
        A('--to', choices=['keychain', 'file'], required=True, help='Destination for the key'),
    )),
)
