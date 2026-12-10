"""`hermes doctor` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('doctor',),
      help='Check configuration and dependencies',
      description='Diagnose issues with Hermes Agent setup',
      arguments=(
        A('--fix', action='store_true', help='Attempt to fix issues automatically'),
        A('--live', action='store_true', help='Opt-in: run one bounded, read-only real-call health probe per configured tool backend (Firecrawl/FAL/browser/MCP/TTS/STT) after the static checks. Makes real network calls.'),
        A('--ack', help='Acknowledge a security advisory by ID and exit. After ack, the advisory will no longer trigger startup banners. Run `hermes doctor` first to see active advisories and their IDs.', metavar='ADVISORY_ID'),
    )),
)
