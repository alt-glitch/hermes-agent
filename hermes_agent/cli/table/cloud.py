"""`hermes cloud` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('cloud',),
      help='Move this Hermes into a Hermes Cloud agent',
      description="List your Hermes Cloud agents, move this Hermes into one (replacing it, or a new one created for it), and undo a move. Uses this install's Nous sign-in (hermes auth add nous).",
      arguments=(
        S(dest='cloud_action'),
    )),
    C(('cloud', 'list'),
      help='List your Hermes Cloud agents'),
    C(('cloud', 'transfer'),
      help='Replace a cloud agent with this Hermes, or create a new one for it',
      description='Back up this Hermes and restore it on a Hermes Cloud agent with hermes import --keep-host: memory, persona, skills, conversations, scheduled jobs, agents, settings and API keys come over; the cloud agent keeps its Nous sign-in, model and provider and Hermes Cloud tools. Messaging bots arrive switched off and scheduled jobs paused, so this machine keeps running them until you move each one. The cloud agent backs itself up first; the command prints how to undo.',
      groups=(False, ),
      arguments=(
        A('--agent', help='The cloud agent to replace', metavar='NAME_OR_ID', mutex=1),
        A('--new', nargs='?', const='', help='Create a new cloud agent (named after this machine unless NAME is given)', metavar='NAME', mutex=1),
        A('--yes', '-y', action='store_true', help='Do not ask for confirmation'),
    )),
    C(('cloud', 'undo'),
      help='Put a cloud agent back the way it was before a transfer',
      arguments=(
        A('--agent', required=True, help='The cloud agent to restore', metavar='NAME_OR_ID'),
        A('--archive', required=True, help='The undo point the transfer printed (a backup on the cloud agent)'),
        A('--yes', '-y', action='store_true', help='Do not ask for confirmation'),
    )),
)
