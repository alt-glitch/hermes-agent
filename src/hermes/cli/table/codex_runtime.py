"""`hermes codex-runtime` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('codex-runtime',),
      help='Manage the optional codex app-server runtime (migrate MCP config)',
      description="Noninteractive counterpart of the /model --runtime slash command. Toggling the runtime itself stays in the chat command (`/model --runtime on|off`); `migrate` re-projects Hermes' mcp_servers + installed codex plugins into the managed block of ~/.codex/config.toml for the selected profile.",
      arguments=(
        S(dest='codex_runtime_action'),
    )),
    C(('codex-runtime', 'migrate'),
      help="Regenerate the hermes-managed block in codex's config.toml",
      description='Idempotent: replaces the managed block, keeps user text verbatim, skips Hermes servers whose name the user already declares outside the block, validates the result as TOML before writing atomically.',
      arguments=(
        A('--dry-run', action='store_true', help='Report what would be written without touching config.toml'),
        A('--json', action='store_true', help='Print the migration report as JSON (for automation)'),
    )),
)
