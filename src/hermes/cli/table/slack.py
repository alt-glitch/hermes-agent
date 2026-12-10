"""`hermes slack` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('slack',),
      help='Slack integration helpers (manifest generation, etc.)',
      description='Slack integration helpers for Hermes.',
      arguments=(
        S(dest='slack_command'),
    )),
    C(('slack', 'manifest'),
      help='Print or write a Slack app manifest with every gateway command registered as a native slash (/btw, /stop, /model, ...)',
      description='Generate a Slack app manifest that registers every gateway command in COMMAND_REGISTRY as a first-class Slack slash command (matching Discord and Telegram parity). Paste the output into Slack app config → Features → App Manifest → Edit, then Save. Reinstall the app if Slack prompts for it.',
      groups=(False, False, ),
      arguments=(
        A('--write', nargs='?', const=True, help='Write manifest to a file instead of stdout. With no PATH writes to $HERMES_HOME/slack-manifest.json.', metavar='PATH'),
        A('--name', help='Bot display name (default: "Hermes")'),
        A('--description', help="Bot description shown in Slack's app directory."),
        A('--long-description', help="Set Slack's long app description (175-4,000 characters).", metavar='TEXT', mutex=1),
        A('--long-description-file', help="Read Slack's long app description from a UTF-8 text file (175-4,000 characters).", metavar='PATH', mutex=1),
        A('--slashes-only', action='store_true', help='Emit only the features.slash_commands array (for merging into an existing manifest manually).'),
        A('--no-assistant', action='store_true', help="Omit Slack AI Assistant mode (assistant_view, assistant:write scope, assistant_thread_* events). DMs then render as a flat chat where bare slash commands (/help, /new) work inline instead of Slack's Assistant thread pane.", mutex=2),
        A('--agent-view', action='store_true', help="Emit Slack's Agent messaging experience (agent_view, app_home_opened + message.im) instead of the legacy assistant_view experience. This changes Slack's app messaging surface and cannot be reversed in Slack after applying the manifest.", mutex=2),
    )),
)
