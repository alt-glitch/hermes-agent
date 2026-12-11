"""`hermes plugins`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Plugins(Args):
    plugins_action: Annotated[str | None, S(dest='plugins_action')]


class PluginsInstall(Args):
    identifier: Annotated[str, A('identifier', help='Bare plugin catalog entry name (see `hermes plugins search`), Git URL, or owner/repo shorthand (e.g. anpicasso/hermes-plugin-chrome-profiles)')]
    force: Annotated[bool, A('--force', '-f', action='store_true', help='Reinstall over an existing plugin (from the same source, your untracked files are kept)')]
    ref: Annotated[str | None, A('--ref', help='Install exactly one immutable 40-character Git commit SHA', metavar='COMMIT_SHA')]
    allow_removed: Annotated[bool, A('--allow-removed', action='store_true', help='DANGEROUS: bypass the catalog removed-plugin blocklist check')]
    no_deps: Annotated[bool, A('--no-deps', action='store_true', help='Download without dependency consent and leave disabled; cannot replace an active plugin', mutex=1)]
    yes_deps: Annotated[bool, A('--yes-deps', action='store_true', help='Answer the Python dependency consent question yourself, so non-interactive installs (SSH automation, CI, Docker entrypoints) finish in one run instead of being refused', mutex=1)]
    enable: Annotated[bool, A('--enable', action='store_true', help='Auto-enable the plugin after install (skip confirmation prompt)', mutex=2)]
    no_enable: Annotated[bool, A('--no-enable', action='store_true', help='Install disabled (skip confirmation prompt); enable later with `hermes plugins enable <name>`', mutex=2)]


class PluginsSearch(Args):
    term: Annotated[str, A('term', nargs='?', default='', help='Query matched against entry names, descriptions and declared tools (omit to list the whole catalog)')]
    json: Annotated[bool, A('--json', action='store_true', help='Print machine-readable JSON')]


class PluginsValidate(Args):
    path: Annotated[str, A('path', help='Path to the plugin directory')]
    install_deps: Annotated[bool, A('--install-deps', action='store_true', help="Install the plugin's declared Python dependencies (pyproject/python_dependencies) into this venv before the capability probe, exactly as `plugins install` would — the catalog CI gate")]
    catalog_entry: Annotated[str | None, A('--catalog-entry', help="The plugin-catalog entry being admitted: its maintainer-reviewed scanner findings (reviewed_scan_findings) apply when the directory is checked out at the entry's sha", metavar='ENTRY_YAML')]
    json: Annotated[bool, A('--json', action='store_true', help='Print machine-readable JSON (for CI)')]


class PluginsUpdate(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Plugin name to update (default: list every plugin with an update and offer them all)')]
    yes: Annotated[bool, A('--yes', '-y', action='store_true', help='With no name: update everything listed without the confirmation question (required without a terminal)')]
    force: Annotated[bool, A('--force', '-f', action='store_true', help='Apply the update even when the security scan returns a caution verdict (a dangerous verdict still blocks). Without it, a terminal asks first')]


class PluginsAutoUpdate(Args):
    state: Annotated[str | None, A('state', nargs='?', choices=['on', 'off'], help='Omit to show the current setting')]


class PluginsAdopt(Args):
    name: Annotated[str, A('name', help='Self-cloned plugin directory name')]


class PluginsTrustUpdateUrl(Args):
    name: Annotated[str, A('name', help='Plugin name')]


class PluginsCheckUpdates(Args):
    json: Annotated[bool, A('--json', action='store_true', help='Print machine-readable JSON (the receipt-section shape)')]


class PluginsRemove(Args):
    name: Annotated[str, A('name', help='Plugin directory name to remove')]


class PluginsList(Args):
    enabled: Annotated[bool, A('--enabled', action='store_true', help='Show only enabled plugins')]
    user: Annotated[bool, A('--user', action='store_true', help='Show only user-installed plugins (including git plugins)')]
    no_bundled: Annotated[bool, A('--no-bundled', action='store_true', help='Hide bundled plugins')]
    plain: Annotated[bool, A('--plain', action='store_true', help='Print compact plain-text output instead of a Rich table')]
    json: Annotated[bool, A('--json', action='store_true', help='Print machine-readable JSON')]


class PluginsEnable(Args):
    name: Annotated[str, A('name', help='Plugin name to enable')]
    allow_tool_override: Annotated[bool, A('--allow-tool-override', action='store_true', help='Grant this plugin permission to replace built-in tools (e.g. shell_exec, write_file). Skips the confirmation prompt.', mutex=1)]
    no_allow_tool_override: Annotated[bool, A('--no-allow-tool-override', action='store_true', help='Enable without granting built-in tool override (skip prompt).', mutex=1)]


class PluginsDisable(Args):
    name: Annotated[str, A('name', help='Plugin name to disable')]


class PluginsCapabilities(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Plugin id to inspect (omit to list all plugins with capabilities)')]


class PluginsIdleTasks(Args):
    name: Annotated[str | None, A('name', nargs='?', help='Plugin id (required with --pause/--resume)')]
    pause: Annotated[str | None, A('--pause', help='Stop running TASK until resumed', metavar='TASK', mutex=1)]
    resume: Annotated[str | None, A('--resume', help='Resume a paused TASK', metavar='TASK', mutex=1)]


class PluginsDoctor(Args):
    target: Annotated[str, A('target', nargs='?', default='.', help='Plugin path or installed plugin id (default: current directory)')]
    ci: Annotated[bool, A('--ci', action='store_true', help='Exit non-zero when validation reports an error')]


class PluginsPackInstall(Args):
    source: Annotated[str, A('source', help='Path to a hermes-pack.yaml file, or an https:// URL')]
    force: Annotated[bool, A('--force', '-f', action='store_true', help='Reinstall plugins that already exist')]


class PluginsPackExport(Args):
    enabled_only: Annotated[bool, A('--enabled-only', action='store_true', help='Only include plugins currently in plugins.enabled')]
    name: Annotated[str, A('--name', default='my-hermes-pack', help='Pack name to embed in the exported YAML')]


class PluginsPackShow(Args):
    source: Annotated[str, A('source', help='Path to a hermes-pack.yaml file, or an https:// URL')]


class PluginsShow(Args):
    name: Annotated[str, A('name', help='Plugin name or key to show')]


class PluginsConfig(Args):
    name: Annotated[str, A('name', help='Plugin name or key to configure')]


NODES = (
    C(('plugins',),
      handler='hermes.plugins.commands:interactive',
      help='Manage and validate plugins',
      description='Install, update, remove, list, or validate native Hermes plugins and portable Agent Plugins v1 packages. Portable packages install disabled.',
      arguments=Plugins),
    C(('plugins', 'install'),
      handler='hermes.plugins.commands:install',
      help='Install a plugin from the curated catalog, a Git URL, or owner/repo',
      groups=(False, False, ),
      arguments=PluginsInstall),
    C(('plugins', 'search'),
      handler='hermes.plugins.commands:search',
      help='Search the curated Hermes plugin catalog',
      arguments=PluginsSearch),
    C(('plugins', 'browse'),
      handler='hermes.plugins.commands:browse',
      help='List every curated plugin catalog entry'),
    C(('plugins', 'validate'),
      handler='hermes.plugins.commands:validate',
      help='Validate a plugin directory for catalog admission (CI gate)',
      arguments=PluginsValidate),
    C(('plugins', 'update'),
      handler='hermes.plugins.commands:update',
      help='Update an installed plugin, or with no name every plugin that has an update',
      arguments=PluginsUpdate),
    C(('plugins', 'auto-update'),
      handler='hermes.plugins.commands:auto_update',
      aliases=('autoupdate',),
      help='Show or set unattended plugin updates (plugins.auto_apply)',
      description="With auto-update on, the gateway's update check (every plugins.auto_update_check_hours) applies the catalog and tracked Git updates `hermes plugins update` would apply, through the same security scan. Updated code loads in new sessions; a widened catalog pin or new capabilities are never accepted unattended. Off by default.",
      arguments=PluginsAutoUpdate),
    C(('plugins', 'adopt'),
      handler='hermes.plugins.commands:adopt',
      help='Adopt a self-cloned plugin dir into provenance tracking',
      description='For plugin dirs you cloned yourself (no install record): read the git origin URL, write the provenance row, and become a tracked git install (check-updates + update).',
      arguments=PluginsAdopt),
    C(('plugins', 'trust-update-url'),
      handler='hermes.plugins.commands:trust_update_url',
      help='Confirm a changed plugin update_url into the saved tag',
      description="The ONLY path that moves a saved update_url tag. When a plugin's manifest changed its update_url (needs-fixing mismatch), running this trusts the new url after review. Never triggered automatically.",
      arguments=PluginsTrustUpdateUrl),
    C(('plugins', 'check-updates'),
      handler='hermes.plugins.commands:check_updates',
      aliases=('check',),
      help='Check whether installed plugins have updates (read-only)',
      description='Standard, read-only update check for every installed plugin: saved-tag update_url feeds (with mismatch protection), git ls-remote for git installs, and a stateless PyPI probe for pip entry-point plugins. NEVER mutates anything — apply with `hermes plugins update <name>`.',
      arguments=PluginsCheckUpdates),
    C(('plugins', 'remove'),
      handler='hermes.plugins.commands:remove',
      aliases=('rm', 'uninstall'),
      help='Remove an installed plugin',
      arguments=PluginsRemove),
    C(('plugins', 'list'),
      handler='hermes.plugins.commands:list_',
      aliases=('ls',),
      help='List installed plugins',
      arguments=PluginsList),
    C(('plugins', 'enable'),
      handler='hermes.plugins.commands:enable',
      help='Enable a disabled plugin',
      groups=(False, ),
      arguments=PluginsEnable),
    C(('plugins', 'disable'),
      handler='hermes.plugins.commands:disable',
      help='Disable a plugin without removing it',
      arguments=PluginsDisable),
    C(('plugins', 'capabilities'),
      handler='hermes.plugins.commands:capabilities',
      help='Show declared vs granted capabilities per plugin',
      description="Show each plugin's declared capabilities (from plugin.yaml) against what the user has granted. Capabilities are a consent and audit layer over host API surfaces — NOT a sandbox.",
      arguments=PluginsCapabilities),
    C(('plugins', 'idle-tasks'),
      handler='hermes.plugins.commands:idle_tasks',
      help='List plugin idle tasks (ctx.register_idle_task) or pause/resume one',
      description="Show each plugin idle task's last run, status and next due time in this profile.",
      groups=(False, ),
      arguments=PluginsIdleTasks),
    C(('plugins', 'doctor'),
      handler='hermes.plugins.commands:doctor',
      help='Validate a plugin with the real runtime contracts',
      arguments=PluginsDoctor),
    C(('plugins', 'pack'),
      help='Declarative, shareable plugin sets (hermes-pack.yaml)',
      description='Install, export, or inspect plugin packs — a single YAML file pinning a set of plugins to exact commit SHAs, with optional non-secret config seeds. Installing a pack fans out to ordinary pinned installs; capability consent stays per-plugin.',
      arguments=(
        S(dest='pack_action'),
    )),
    C(('plugins', 'pack', 'install'),
      handler='hermes.plugins.commands:pack',
      help='Review and install a pack from a file path or https URL',
      arguments=PluginsPackInstall),
    C(('plugins', 'pack', 'export'),
      handler='hermes.plugins.commands:pack',
      help='Emit a pack YAML for the current install on stdout',
      arguments=PluginsPackExport),
    C(('plugins', 'pack', 'show'),
      handler='hermes.plugins.commands:pack',
      help='Dry-run: parse and display a pack without installing',
      arguments=PluginsPackShow),
    C(('plugins', 'show'),
      handler='hermes.plugins.commands:show',
      aliases=('info',),
      help='Show details for a single plugin (including emits/listens)',
      arguments=PluginsShow),
    C(('plugins', 'config'),
      handler='hermes.plugins.commands:config',
      aliases=('configure', 'settings'),
      help="View and edit a plugin's settings",
      description='Interactive editor for the settings a plugin declares in its manifest (config_schema and requires_env). Without a terminal, prints them instead.',
      arguments=PluginsConfig),
)
