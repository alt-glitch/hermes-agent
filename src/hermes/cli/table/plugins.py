"""`hermes plugins` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('plugins',),
      help='Manage and validate plugins',
      description='Install, update, remove, list, or validate native Hermes plugins and portable Agent Plugins v1 packages. Portable packages install disabled.',
      arguments=(
        S(dest='plugins_action'),
    )),
    C(('plugins', 'install'),
      help='Install a plugin from the curated catalog, a Git URL, or owner/repo',
      groups=(False, False, ),
      arguments=(
        A('identifier', help='Bare plugin catalog entry name (see `hermes plugins search`), Git URL, or owner/repo shorthand (e.g. anpicasso/hermes-plugin-chrome-profiles)'),
        A('--force', '-f', action='store_true', help='Reinstall over an existing plugin (from the same source, your untracked files are kept)'),
        A('--ref', help='Install exactly one immutable 40-character Git commit SHA', metavar='COMMIT_SHA'),
        A('--allow-removed', action='store_true', help='DANGEROUS: bypass the catalog removed-plugin blocklist check'),
        A('--no-deps', action='store_true', help='Download without dependency consent and leave disabled; cannot replace an active plugin', mutex=1),
        A('--yes-deps', action='store_true', help='Answer the Python dependency consent question yourself, so non-interactive installs (SSH automation, CI, Docker entrypoints) finish in one run instead of being refused', mutex=1),
        A('--enable', action='store_true', help='Auto-enable the plugin after install (skip confirmation prompt)', mutex=2),
        A('--no-enable', action='store_true', help='Install disabled (skip confirmation prompt); enable later with `hermes plugins enable <name>`', mutex=2),
    )),
    C(('plugins', 'search'),
      help='Search the curated Hermes plugin catalog',
      arguments=(
        A('term', nargs='?', default='', help='Query matched against entry names, descriptions and declared tools (omit to list the whole catalog)'),
        A('--json', action='store_true', help='Print machine-readable JSON'),
    )),
    C(('plugins', 'browse'),
      help='List every curated plugin catalog entry'),
    C(('plugins', 'validate'),
      help='Validate a plugin directory for catalog admission (CI gate)',
      arguments=(
        A('path', help='Path to the plugin directory'),
        A('--install-deps', action='store_true', help="Install the plugin's declared Python dependencies (pyproject/python_dependencies) into this venv before the capability probe, exactly as `plugins install` would — the catalog CI gate"),
        A('--catalog-entry', help="The plugin-catalog entry being admitted: its maintainer-reviewed scanner findings (reviewed_scan_findings) apply when the directory is checked out at the entry's sha", metavar='ENTRY_YAML'),
        A('--json', action='store_true', help='Print machine-readable JSON (for CI)'),
    )),
    C(('plugins', 'update'),
      help='Update an installed plugin, or with no name every plugin that has an update',
      arguments=(
        A('name', nargs='?', help='Plugin name to update (default: list every plugin with an update and offer them all)'),
        A('--yes', '-y', action='store_true', help='With no name: update everything listed without the confirmation question (required without a terminal)'),
        A('--force', '-f', action='store_true', help='Apply the update even when the security scan returns a caution verdict (a dangerous verdict still blocks). Without it, a terminal asks first'),
    )),
    C(('plugins', 'auto-update'),
      aliases=('autoupdate',),
      help='Show or set unattended plugin updates (plugins.auto_apply)',
      description="With auto-update on, the gateway's update check (every plugins.auto_update_check_hours) applies the catalog and tracked Git updates `hermes plugins update` would apply, through the same security scan. Updated code loads in new sessions; a widened catalog pin or new capabilities are never accepted unattended. Off by default.",
      arguments=(
        A('state', nargs='?', choices=['on', 'off'], help='Omit to show the current setting'),
    )),
    C(('plugins', 'adopt'),
      help='Adopt a self-cloned plugin dir into provenance tracking',
      description='For plugin dirs you cloned yourself (no install record): read the git origin URL, write the provenance row, and become a tracked git install (check-updates + update).',
      arguments=(
        A('name', help='Self-cloned plugin directory name'),
    )),
    C(('plugins', 'trust-update-url'),
      help='Confirm a changed plugin update_url into the saved tag',
      description="The ONLY path that moves a saved update_url tag. When a plugin's manifest changed its update_url (needs-fixing mismatch), running this trusts the new url after review. Never triggered automatically.",
      arguments=(
        A('name', help='Plugin name'),
    )),
    C(('plugins', 'check-updates'),
      aliases=('check',),
      help='Check whether installed plugins have updates (read-only)',
      description='Standard, read-only update check for every installed plugin: saved-tag update_url feeds (with mismatch protection), git ls-remote for git installs, and a stateless PyPI probe for pip entry-point plugins. NEVER mutates anything — apply with `hermes plugins update <name>`.',
      arguments=(
        A('--json', action='store_true', help='Print machine-readable JSON (the receipt-section shape)'),
    )),
    C(('plugins', 'remove'),
      aliases=('rm', 'uninstall'),
      help='Remove an installed plugin',
      arguments=(
        A('name', help='Plugin directory name to remove'),
    )),
    C(('plugins', 'list'),
      aliases=('ls',),
      help='List installed plugins',
      arguments=(
        A('--enabled', action='store_true', help='Show only enabled plugins'),
        A('--user', action='store_true', help='Show only user-installed plugins (including git plugins)'),
        A('--no-bundled', action='store_true', help='Hide bundled plugins'),
        A('--plain', action='store_true', help='Print compact plain-text output instead of a Rich table'),
        A('--json', action='store_true', help='Print machine-readable JSON'),
    )),
    C(('plugins', 'enable'),
      help='Enable a disabled plugin',
      groups=(False, ),
      arguments=(
        A('name', help='Plugin name to enable'),
        A('--allow-tool-override', action='store_true', help='Grant this plugin permission to replace built-in tools (e.g. shell_exec, write_file). Skips the confirmation prompt.', mutex=1),
        A('--no-allow-tool-override', action='store_true', help='Enable without granting built-in tool override (skip prompt).', mutex=1),
    )),
    C(('plugins', 'disable'),
      help='Disable a plugin without removing it',
      arguments=(
        A('name', help='Plugin name to disable'),
    )),
    C(('plugins', 'capabilities'),
      help='Show declared vs granted capabilities per plugin',
      description="Show each plugin's declared capabilities (from plugin.yaml) against what the user has granted. Capabilities are a consent and audit layer over host API surfaces — NOT a sandbox.",
      arguments=(
        A('name', nargs='?', help='Plugin id to inspect (omit to list all plugins with capabilities)'),
    )),
    C(('plugins', 'idle-tasks'),
      help='List plugin idle tasks (ctx.register_idle_task) or pause/resume one',
      description="Show each plugin idle task's last run, status and next due time in this profile.",
      groups=(False, ),
      arguments=(
        A('name', nargs='?', help='Plugin id (required with --pause/--resume)'),
        A('--pause', help='Stop running TASK until resumed', metavar='TASK', mutex=1),
        A('--resume', help='Resume a paused TASK', metavar='TASK', mutex=1),
    )),
    C(('plugins', 'doctor'),
      help='Validate a plugin with the real runtime contracts',
      arguments=(
        A('target', nargs='?', default='.', help='Plugin path or installed plugin id (default: current directory)'),
        A('--ci', action='store_true', help='Exit non-zero when validation reports an error'),
    )),
    C(('plugins', 'pack'),
      help='Declarative, shareable plugin sets (hermes-pack.yaml)',
      description='Install, export, or inspect plugin packs — a single YAML file pinning a set of plugins to exact commit SHAs, with optional non-secret config seeds. Installing a pack fans out to ordinary pinned installs; capability consent stays per-plugin.',
      arguments=(
        S(dest='pack_action'),
    )),
    C(('plugins', 'pack', 'install'),
      help='Review and install a pack from a file path or https URL',
      arguments=(
        A('source', help='Path to a hermes-pack.yaml file, or an https:// URL'),
        A('--force', '-f', action='store_true', help='Reinstall plugins that already exist'),
    )),
    C(('plugins', 'pack', 'export'),
      help='Emit a pack YAML for the current install on stdout',
      arguments=(
        A('--enabled-only', action='store_true', help='Only include plugins currently in plugins.enabled'),
        A('--name', default='my-hermes-pack', help='Pack name to embed in the exported YAML'),
    )),
    C(('plugins', 'pack', 'show'),
      help='Dry-run: parse and display a pack without installing',
      arguments=(
        A('source', help='Path to a hermes-pack.yaml file, or an https:// URL'),
    )),
    C(('plugins', 'show'),
      aliases=('info',),
      help='Show details for a single plugin (including emits/listens)',
      arguments=(
        A('name', help='Plugin name or key to show'),
    )),
    C(('plugins', 'config'),
      aliases=('configure', 'settings'),
      help="View and edit a plugin's settings",
      description='Interactive editor for the settings a plugin declares in its manifest (config_schema and requires_env). Without a terminal, prints them instead.',
      arguments=(
        A('name', help='Plugin name or key to configure'),
    )),
)
