"""`hermes migrate`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers

_SOURCE = "Where the agent's setup (or, for Grok Bot, its export file) is"


class Migrate(Args):
    migrate_type: Annotated[str | None, S(dest='migrate_type')]


class Xai(Args):
    apply: Annotated[bool, A('--apply', action='store_true', help='Rewrite config.yaml in-place (default: dry-run, no writes)')]
    no_backup: Annotated[bool, A('--no-backup', action='store_true', help='Skip the timestamped backup of config.yaml when applying')]


class Relay(Args):
    all_profiles: Annotated[bool, A('--all-profiles', action='store_true', help='Migrate the default home and every named profile (what `hermes update` does)')]
    no_validate: Annotated[bool, A('--no-validate', action='store_true', help="Skip activating the generated file through Relay's validator before writing it")]


class OpenClaw(Args):
    source: Annotated[str | None, A('--source', help=_SOURCE)]
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='Preview only')]
    overwrite: Annotated[bool, A('--overwrite', action='store_true', help='Replace existing items on name conflicts')]
    yes: Annotated[bool, A('-y', '--yes', action='store_true', help='Skip the confirmation prompt')]
    migrate_secrets: Annotated[bool, A('--migrate-secrets', action='store_true', help="Also import OpenClaw's allowlisted API keys and bot tokens")]


class Agent(Args):
    source: Annotated[str | None, A('--source', help=_SOURCE)]
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='Preview only')]
    overwrite: Annotated[bool, A('--overwrite', action='store_true', help='Replace existing items on name conflicts')]
    yes: Annotated[bool, A('-y', '--yes', action='store_true', help='Skip the confirmation prompt')]


class Routines(Args):
    source: Annotated[str | None, A('--source', help=_SOURCE)]
    dry_run: Annotated[bool, A('--dry-run', action='store_true', help='Preview only')]
    overwrite: Annotated[bool, A('--overwrite', action='store_true', help='Replace existing items on name conflicts')]
    yes: Annotated[bool, A('-y', '--yes', action='store_true', help='Skip the confirmation prompt')]
    activate_routines: Annotated[bool, A('--activate-routines', action='store_true', help='Create the imported cron jobs running instead of paused')]
    bot: Annotated[list[str] | None, A('--bot', action='append', help='Only this Bot or agent, by name (repeatable)', metavar='NAME')]


_agents = handlers('hermes.cli.commands.migrate.agents')
# The agent-importers plugin is left out of this version (operator, 2026-12-13): the command says so and changes
# nothing, so its help must not promise a catalog install (contracts/intended/cli, REASONS.md).
_DESCRIBE = ("Import your {} setup into the active profile through the agent-importers plugin, which is not "
             "available in this version: the command says so and changes nothing.")

NODES = (
    C(('migrate',),
      handler=_agents('offer'),
      help='Move over from another agent, or migrate retired models and deprecated settings',
      description="With no type: find another agent's setup on this computer (OpenClaw, Claude Code, Codex CLI, Cursor, Grok Bot, OpenBot) and offer to import it. Name an agent to import from it; xai and relay rewrite deprecated settings in the active config.yaml.",
      arguments=Migrate),
    C(('migrate', 'xai'),
      handler='hermes.cli.commands.migrate.xai:run',
      help='Migrate xAI models scheduled for retirement on May 15, 2026',
      description='Scan config.yaml for references to xAI models retiring on May 15, 2026 and, with --apply, rewrite them in-place to the official replacements per the xAI migration guide. The original config.yaml is backed up before any rewrite.',
      arguments=Xai),
    C(('migrate', 'relay'),
      handler='hermes.cli.commands.migrate.relay:run',
      help='Convert legacy HERMES_NEMO_RELAY_ATIF_*/ATOF_* exporter vars into relay-plugins.toml',
      description='The NeMo Relay cutover stopped reading the legacy exporter variables. Generate <hermes home>/relay-plugins.toml from them, point HERMES_NEMO_RELAY_PLUGINS_TOML at it, and comment the legacy lines out. `hermes update` runs this for every profile automatically.',
      arguments=Relay),
    C(('migrate', 'openclaw'), handler=_agents('openclaw'), help='Import your OpenClaw setup into Hermes',
      description=_DESCRIBE.format('OpenClaw'), arguments=OpenClaw),
    C(('migrate', 'claude-code'), handler=_agents('claude_code'), help='Import your Claude Code setup into Hermes',
      description=_DESCRIBE.format('Claude Code'), arguments=Agent),
    C(('migrate', 'codex'), handler=_agents('codex'), help='Import your Codex CLI setup into Hermes',
      description=_DESCRIBE.format('Codex CLI'), arguments=Agent),
    C(('migrate', 'cursor'), handler=_agents('cursor'), help='Import your Cursor setup into Hermes',
      description=_DESCRIBE.format('Cursor'), arguments=Agent),
    C(('migrate', 'grok-bot'), handler=_agents('grok_bot'), help='Import your Grok Bot setup into Hermes',
      description=_DESCRIBE.format('Grok Bot'), arguments=Routines),
    C(('migrate', 'openbot'), handler=_agents('openbot'), help='Import your OpenBot setup into Hermes',
      description=_DESCRIBE.format('OpenBot'), arguments=Routines),
)
