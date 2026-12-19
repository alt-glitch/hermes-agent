"""`hermes slack`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers


class Manifest(Args):
    write: Annotated[str | bool | None, A('--write', nargs='?', const=True, help='Write manifest to a file instead of stdout. With no PATH writes to $HERMES_HOME/slack-manifest.json.', metavar='PATH')]
    name: Annotated[str | None, A('--name', help='Bot display name (default: "Hermes")')]
    description: Annotated[str | None, A('--description', help="Bot description shown in Slack's app directory.")]
    long_description: Annotated[str | None, A('--long-description', help="Set Slack's long app description (175-4,000 characters).", metavar='TEXT', mutex=1)]
    long_description_file: Annotated[str | None, A('--long-description-file', help="Read Slack's long app description from a UTF-8 text file (175-4,000 characters).", metavar='PATH', mutex=1)]
    slashes_only: Annotated[bool, A('--slashes-only', action='store_true', help='Emit only the features.slash_commands array (for merging into an existing manifest manually).')]
    no_assistant: Annotated[bool, A('--no-assistant', action='store_true', help="Omit Slack AI Assistant mode (assistant_view, assistant:write scope, assistant_thread_* events). DMs then render as a flat chat where bare slash commands (/help, /new) work inline instead of Slack's Assistant thread pane.", mutex=2)]
    agent_view: Annotated[bool, A('--agent-view', action='store_true', help="Emit Slack's Agent messaging experience (agent_view, app_home_opened + message.im) instead of the legacy assistant_view experience. This changes Slack's app messaging surface and cannot be reversed in Slack after applying the manifest.", mutex=2)]


_slack = handlers('hermes.cli.commands.slack')

NODES = (
    C(('slack',),
      handler=_slack('usage'),
      help='Slack integration helpers (manifest generation, etc.)',
      description='Slack integration helpers for Hermes.',
      arguments=(
        S(dest='slack_command'),
    )),
    C(('slack', 'manifest'),
      help='Print or write a Slack app manifest with every gateway command registered as a native slash (/btw, /stop, /model, ...)',
      description='Generate a Slack app manifest that registers every gateway command in COMMAND_REGISTRY as a first-class Slack slash command (matching Discord and Telegram parity). Paste the output into Slack app config → Features → App Manifest → Edit, then Save. Reinstall the app if Slack prompts for it.',
      groups=(False, False, ),
      handler=_slack('manifest'),
      arguments=Manifest,
    ),
)
