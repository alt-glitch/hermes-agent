"""`hermes pairing`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('pairing',),
      help='Manage DM pairing codes for user authorization',
      description='Approve or revoke user access via pairing codes',
      arguments=(
        S(dest='pairing_action'),
    )),
    C(('pairing', 'list'),
      help='Show pending + approved users'),
    C(('pairing', 'approve'),
      help='Approve a pairing request',
      arguments=(
        A('platform', help='Platform name (telegram, discord, slack, whatsapp)'),
        A('code', help="Request ID from 'pairing list', or the code the bot DM'd the user", metavar='request-id|code'),
    )),
    C(('pairing', 'revoke'),
      help='Revoke user access',
      arguments=(
        A('platform', help='Platform name'),
        A('user_id', help='User ID to revoke'),
    )),
    C(('pairing', 'clear-pending'),
      help='Clear all pending codes'),
)
