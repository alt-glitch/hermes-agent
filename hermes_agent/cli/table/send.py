"""`hermes send` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, H

NODES = (
    C(('send',),
      help='Send a message to a configured platform (scripts, cron jobs, CI).',
      formatter='raw_description',
      description=H("Pipe text from any shell script to any messaging platform Hermes is already configured for. Reuses the gateway's platform credentials ({home_path}/.env + {home_path}/config.yaml) — no LLM, no agent loop, no running gateway required for bot-token platforms like Telegram/Discord/Slack/Signal."),
      epilog='Examples:\n  hermes send --to telegram "deploy finished"\n  echo "RAM 92%" | hermes send --to telegram:-1001234567890\n  hermes send --to discord:#ops --file ./report.md\n  hermes send --to slack:#eng --subject "[CI]" --file build.log\n  hermes send --to whatsapp:GROUP@g.us --mention 15551234567 "@15551234567 hello"\n  hermes send --to telegram "MEDIA:./chart.png"   # send a media attachment\n  hermes send --list                  # all platforms\n  hermes send --list telegram         # filter by platform\n\nExit codes: 0 ok, 1 delivery/backend error, 2 usage error.',
      arguments=(
        A('-t', '--to', help="Delivery target. Format: 'platform' (home channel), 'platform:chat_id', 'platform:chat_id:thread_id', or 'platform:#channel-name'. Examples: telegram, telegram:-1001234567890:17585, discord:#ops, slack:C0123ABCD, signal:+15551234567.", metavar='TARGET'),
        A('message', nargs='?', help='Message text. If omitted, read from --file or stdin.'),
        A('-f', '--file', help="Read message body from PATH (text only). Use '-' to force stdin. To send an image/document as an attachment, use MEDIA:<path> in the message text instead.", metavar='PATH'),
        A('-s', '--subject', help='Prepend a subject/header line before the message body.', metavar='LINE'),
        A('--mention', action='append', help='WhatsApp only: add a native participant mention. Repeat for multiple recipients; bare phone numbers are normalized to JIDs. Include each matching @<number> near the start of the message text.', metavar='PHONE_OR_JID', dest='mentions'),
        A('-l', '--list', action='store_true', help='List available targets. Optional positional filter: `hermes send --list telegram`.', dest='list_targets'),
        A('-q', '--quiet', action='store_true', help='Suppress stdout on success (exit code only).'),
        A('--json', action='store_true', help='Emit raw JSON result instead of human-readable output.'),
    )),
)
