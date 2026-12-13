"""`hermes codex-runtime`: its command paths, in the order its help lists them."""

from hermes.cli.spec import A, C, S

NODES = (
    C(('codex-runtime',),
      handler='hermes.cli.commands.group_help:main',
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
