"""`hermes usage` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C

NODES = (
    C(('usage',),
      help='Show account rate-limit windows (the /usage block) without starting a session',
      description="Fetch the configured provider's account limits (Codex 5h/weekly windows, plan, banked resets; Anthropic OAuth windows; OpenRouter credits) — the same block the /usage slash command prints — and exit. Exit code 1 when no credential is configured or the fetch fails.",
      arguments=(
        A('--provider', help='Provider to query (default: the configured model provider)'),
        A('--json', action='store_true', help='Print one JSON document instead of the human-readable block'),
    )),
)
