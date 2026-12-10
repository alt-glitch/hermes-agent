"""`hermes migrate` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('migrate',),
      help='Move over from another agent, or migrate retired models and deprecated settings',
      description="With no type: find another agent's setup on this computer (OpenClaw, Claude Code, Codex CLI, Cursor, Grok Bot, OpenBot) and offer to import it. Name an agent to import from it; xai and relay rewrite deprecated settings in the active config.yaml.",
      arguments=(
        S(dest='migrate_type'),
    )),
    C(('migrate', 'xai'),
      help='Migrate xAI models scheduled for retirement on May 15, 2026',
      description='Scan config.yaml for references to xAI models retiring on May 15, 2026 and, with --apply, rewrite them in-place to the official replacements per the xAI migration guide. The original config.yaml is backed up before any rewrite.',
      arguments=(
        A('--apply', action='store_true', help='Rewrite config.yaml in-place (default: dry-run, no writes)'),
        A('--no-backup', action='store_true', help='Skip the timestamped backup of config.yaml when applying'),
    )),
    C(('migrate', 'relay'),
      help='Convert legacy HERMES_NEMO_RELAY_ATIF_*/ATOF_* exporter vars into relay-plugins.toml',
      description='The NeMo Relay cutover stopped reading the legacy exporter variables. Generate <hermes home>/relay-plugins.toml from them, point HERMES_NEMO_RELAY_PLUGINS_TOML at it, and comment the legacy lines out. `hermes update` runs this for every profile automatically.',
      arguments=(
        A('--all-profiles', action='store_true', help='Migrate the default home and every named profile (what `hermes update` does)'),
        A('--no-validate', action='store_true', help="Skip activating the generated file through Relay's validator before writing it"),
    )),
    C(('migrate', 'openclaw'),
      help='Import your OpenClaw setup into Hermes',
      description='Import your OpenClaw setup into the active profile through the agent-importers plugin (installed from the plugin catalog when missing). Always previews first and asks before changing anything.',
      arguments=(
        A('--source', help="Where the agent's setup (or, for Grok Bot, its export file) is"),
        A('--dry-run', action='store_true', help='Preview only'),
        A('--overwrite', action='store_true', help='Replace existing items on name conflicts'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
        A('--migrate-secrets', action='store_true', help="Also import OpenClaw's allowlisted API keys and bot tokens"),
    ),
      defaults={'migrate_agent': 'openclaw'}),
    C(('migrate', 'claude-code'),
      help='Import your Claude Code setup into Hermes',
      description='Import your Claude Code setup into the active profile through the agent-importers plugin (installed from the plugin catalog when missing). Always previews first and asks before changing anything.',
      arguments=(
        A('--source', help="Where the agent's setup (or, for Grok Bot, its export file) is"),
        A('--dry-run', action='store_true', help='Preview only'),
        A('--overwrite', action='store_true', help='Replace existing items on name conflicts'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
    ),
      defaults={'migrate_agent': 'claude-code'}),
    C(('migrate', 'codex'),
      help='Import your Codex CLI setup into Hermes',
      description='Import your Codex CLI setup into the active profile through the agent-importers plugin (installed from the plugin catalog when missing). Always previews first and asks before changing anything.',
      arguments=(
        A('--source', help="Where the agent's setup (or, for Grok Bot, its export file) is"),
        A('--dry-run', action='store_true', help='Preview only'),
        A('--overwrite', action='store_true', help='Replace existing items on name conflicts'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
    ),
      defaults={'migrate_agent': 'codex'}),
    C(('migrate', 'cursor'),
      help='Import your Cursor setup into Hermes',
      description='Import your Cursor setup into the active profile through the agent-importers plugin (installed from the plugin catalog when missing). Always previews first and asks before changing anything.',
      arguments=(
        A('--source', help="Where the agent's setup (or, for Grok Bot, its export file) is"),
        A('--dry-run', action='store_true', help='Preview only'),
        A('--overwrite', action='store_true', help='Replace existing items on name conflicts'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
    ),
      defaults={'migrate_agent': 'cursor'}),
    C(('migrate', 'grok-bot'),
      help='Import your Grok Bot setup into Hermes',
      description='Import your Grok Bot setup into the active profile through the agent-importers plugin (installed from the plugin catalog when missing). Always previews first and asks before changing anything.',
      arguments=(
        A('--source', help="Where the agent's setup (or, for Grok Bot, its export file) is"),
        A('--dry-run', action='store_true', help='Preview only'),
        A('--overwrite', action='store_true', help='Replace existing items on name conflicts'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
        A('--activate-routines', action='store_true', help='Create the imported cron jobs running instead of paused'),
        A('--bot', action='append', help='Only this Bot or agent, by name (repeatable)', metavar='NAME'),
    ),
      defaults={'migrate_agent': 'grok-bot'}),
    C(('migrate', 'openbot'),
      help='Import your OpenBot setup into Hermes',
      description='Import your OpenBot setup into the active profile through the agent-importers plugin (installed from the plugin catalog when missing). Always previews first and asks before changing anything.',
      arguments=(
        A('--source', help="Where the agent's setup (or, for Grok Bot, its export file) is"),
        A('--dry-run', action='store_true', help='Preview only'),
        A('--overwrite', action='store_true', help='Replace existing items on name conflicts'),
        A('-y', '--yes', action='store_true', help='Skip the confirmation prompt'),
        A('--activate-routines', action='store_true', help='Create the imported cron jobs running instead of paused'),
        A('--bot', action='append', help='Only this Bot or agent, by name (repeatable)', metavar='NAME'),
    ),
      defaults={'migrate_agent': 'openbot'}),
)
