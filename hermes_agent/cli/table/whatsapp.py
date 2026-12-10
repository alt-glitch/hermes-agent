"""`hermes whatsapp` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('whatsapp',),
      help='Set up WhatsApp integration',
      description='Configure WhatsApp and pair via QR code',
      arguments=(
        A('--passkey-browser', help='Local Chrome/Edge executable for interactive passkey verification', metavar='EXECUTABLE'),
    )),
)
