"""The root of the `hermes` command table: the root parser's own row and the top-level commands.

Each top-level command's rows live in the module its `TopRow` names, imported only when the
command is chosen; the root help page and the argv scan need nothing beyond this module.
"""

from typing import Annotated

from hermes.cli.spec import A, Args, C, H, S, TopRow


class Root(Args):
    version: Annotated[bool, A('--version', '-V', action='store_true', help='Show version and exit')]
    oneshot: Annotated[str | None, A('-z', '--oneshot', help='One-shot mode: send a single prompt and print ONLY the final response text to stdout. No banner, no spinner, no tool previews, no session_id line. Tools, memory, rules, and AGENTS.md in the CWD are loaded as normal; approvals are auto-bypassed. Intended for scripts / pipes.', metavar='PROMPT')]
    usage_file: Annotated[str | None, A('--usage-file', help='One-shot mode only: after the run, write a JSON usage report (estimated cost, token counts, model, api_calls) to PATH. The report is written even when the run fails, so pipelines can always account for spend. No effect outside -z/--oneshot.', metavar='PATH')]
    cpu_profile: Annotated[str | None, A('--cpu-profile', help="Profile this process with cProfile and write PATH (pstats) plus PATH.txt (top functions) on exit. A relative PATH goes under the profile's logs/profiles/. Adds overhead for as long as the process runs; under --tui it profiles the launcher, not the agent backend.", metavar='PATH')]
    model: Annotated[str | None, A('-m', '--model', help='Model override for this invocation (e.g. anthropic/claude-sonnet-4.6). Applies to -z/--oneshot and --tui. Also settable via HERMES_INFERENCE_MODEL env var.')]
    provider: Annotated[str | None, A('--provider', help='Provider override for this invocation (e.g. openrouter, anthropic). Applies to -z/--oneshot and --tui. The persistent provider lives in config.yaml under model.provider — use `hermes setup` or edit the file to change it.')]
    reasoning: Annotated[str | None, A('--reasoning', help='Reasoning effort for this invocation: none, minimal, low, medium, high, xhigh, max, or ultra. Overrides agent.reasoning_effort in config.yaml for this run only; the persistent level lives there (or per-model under agent.reasoning_overrides).', metavar='LEVEL')]
    toolsets: Annotated[str | None, A('-t', '--toolsets', help='Comma-separated toolsets to enable for this invocation. Applies to -z/--oneshot and --tui.')]
    resume: Annotated[str | None, A('--resume', '-r', help="Resume a previous session by ID or title, or pass 'latest' for the most recent session (workspace-scoped, like -c with no name)", metavar='SESSION')]
    no_restore_cwd: Annotated[bool, A('--no-restore-cwd', action='store_true', help="Don't cd into a resumed session's recorded working directory.")]
    in_dir: Annotated[str | None, A('--in', help="Change into DIR before starting or resuming. Combined with '--resume latest' or -c, the most recent session for DIR's workspace is picked, and the session stays in DIR (skips the recorded-cwd restore).", metavar='DIR', dest='in_dir')]
    continue_last: Annotated[str | bool | None, A('--continue', '-c', nargs='?', const=True, help='Resume a session by name, or the most recent if no name given', metavar='SESSION_NAME', dest='continue_last')]
    worktree: Annotated[bool, A('--worktree', '-w', action='store_true', help='Run in an isolated git worktree (for parallel agents)')]
    accept_hooks: Annotated[bool, A('--accept-hooks', action='store_true', help="Auto-approve any unseen shell hooks declared in config.yaml without a TTY prompt.  Equivalent to HERMES_ACCEPT_HOOKS=1 or hooks_auto_accept: true in config.yaml.  Use on CI / headless runs that can't prompt.")]
    skills: Annotated[list[str] | None, A('--skills', '-s', action='append', help='Preload one or more skills for the session (repeat flag or comma-separate)')]
    yolo: Annotated[bool, A('--yolo', action='store_true', help='Bypass all dangerous command approval prompts (use at your own risk)')]
    pass_session_id: Annotated[bool, A('--pass-session-id', action='store_true', help="Include the session ID in the agent's system prompt")]
    checkpoints: Annotated[bool, A('--checkpoints', action='store_true', help='Enable filesystem checkpoints before destructive file operations (use /rollback to restore)')]
    ignore_user_config: Annotated[bool, A('--ignore-user-config', action='store_true', help=H('Ignore {home}/config.yaml and fall back to built-in defaults (credentials in .env are still loaded)'))]
    ignore_rules: Annotated[bool, A('--ignore-rules', action='store_true', help='Skip auto-injection of AGENTS.md, SOUL.md, .cursorrules, memory, and preloaded skills')]
    safe_mode: Annotated[bool, A('--safe-mode', action='store_true', help='Troubleshooting mode: disable ALL customizations — user config, AGENTS.md/memory injection, plugins, and MCP servers (implies --ignore-user-config and --ignore-rules)')]
    tui: Annotated[bool, A('--tui', action='store_true', help='Launch the modern TUI instead of the classic REPL')]
    tui_native: Annotated[bool, A('--native', '--tui-native', action='store_true', help='With --tui: use native terminal scrollback and disable mouse tracking', dest='tui_native')]
    cli: Annotated[bool, A('--cli', action='store_true', help='Force the classic prompt_toolkit REPL (overrides display.interface=tui)')]
    tui_dev: Annotated[bool, A('--dev', action='store_true', help='With --tui: run TypeScript sources via tsx (skip dist build)', dest='tui_dev')]
    command: Annotated[str | None, S(dest='command', help='Command to run', metavar='<command>')]


ROOT = C((),
      handler='hermes.cli.commands.chat:main',
      config_free=True,
      flags={'version': 'hermes.cli.commands.version:main',
             'oneshot': 'hermes.cli.commands.oneshot:main'},
      formatter='raw_description',
      description='Hermes Agent - AI assistant with tool-calling capabilities',
      epilog='\nExamples:\n    hermes                        Start interactive chat\n    hermes chat -q "Hello"        Single query mode\n    hermes --tui                  Launch the modern TUI (or set display.interface: tui)\n    hermes --cli                  Force the classic REPL (overrides display.interface: tui)\n    hermes -c                     Resume the most recent session\n    hermes -c "my project"        Resume a session by name (latest in lineage)\n    hermes --resume <session_id>  Resume a specific session by ID\n    hermes --resume latest        Resume the most recent session (same as -c)\n    hermes --tui --resume latest --in ./dir   Resume ./dir\'s latest session in the TUI\n    hermes setup                  Run setup wizard\n    hermes logout                 Clear stored authentication\n    hermes auth add <provider>    Add a pooled credential\n    hermes auth list              List pooled credentials\n    hermes auth remove <p> <t>    Remove pooled credential by index, id, or label\n    hermes auth reset <p> [t]     Clear exhaustion status for a provider, or one credential\n    hermes auth priority <p> <t> <n>  Move a pooled credential to priority n (0 = tried first)\n    hermes auth refresh <p> [t]   Refresh a pooled OAuth credential and clear its cooldown\n    hermes model                  Select default model\n    hermes fallback [list]        Show fallback provider chain\n    hermes fallback add           Add a fallback provider (same picker as `hermes model`)\n    hermes fallback remove        Remove a fallback provider from the chain\n    hermes fallback check [--live]  Check each fallback entry can be used (exit 1 if not)\n    hermes config                 View configuration\n    hermes config edit            Edit config in $EDITOR\n    hermes config set model gpt-4 Set a config value\n    hermes gateway                Run messaging gateway\n    hermes gateway install        Install gateway background service\n    hermes gateway start          Start the installed gateway service\n    hermes gateway stop           Stop the gateway service\n    hermes gateway status         Show gateway status\n    hermes -p <profile> <cmd>     Run any command against a named profile\'s\n                                  home (also --profile) — e.g. hermes -p coder gateway stop\n    hermes -s hermes-agent-dev,github-auth\n    hermes -w                     Start in isolated git worktree\n    hermes sessions list          List past sessions\n    hermes sessions browse        Interactive session picker\n    hermes sessions rename ID T   Rename/title a session\n    hermes logs                   View agent.log (last 50 lines)\n    hermes logs -f                Follow agent.log in real time\n    hermes logs errors            View errors.log\n    hermes logs --since 1h        Lines from the last hour\n    hermes debug share             Upload debug report for support\n    hermes console                Open the safe Hermes command console\n    hermes update                 Update to latest version\n    hermes dashboard              Start web UI dashboard (port 9119)\n    hermes dashboard --stop       Stop running dashboard processes\n    hermes dashboard --status     List running dashboard processes\n\nFor more help on a command:\n    hermes <command> --help\n',
      arguments=Root)

# Top-level commands in registration order, which is the --help order.
COMMANDS = (
    TopRow('chat', (), 'Interactive chat with the agent', 'chat'),
    TopRow('model', (), 'Select default model and provider', 'model'),
    TopRow('moa', (), 'Configure Mixture of Agents provider/model slots', 'moa'),
    TopRow('fallback', (), 'Manage fallback providers (tried when the primary model fails)', 'fallback'),
    TopRow('worktree', (), 'Audit and reclaim accumulated git worktrees and merged branches', 'worktree'),
    TopRow('browser', (), 'Real-profile browsing helpers (close a browser locking its profile)', 'browser'),
    TopRow('secrets', (), 'Manage external secret sources (Bitwarden, 1Password)', 'secrets'),
    TopRow('egress', (), 'Manage the iron-proxy egress credential-injection firewall', 'egress'),
    TopRow('migrate', (), 'Move over from another agent, or migrate retired models and deprecated settings', 'migrate'),
    TopRow('codex-runtime', (), 'Manage the optional codex app-server runtime (migrate MCP config)', 'codex_runtime'),
    TopRow('gateway', (), 'Messaging gateway management', 'gateway'),
    TopRow('proxy', (), 'Local OpenAI-compatible proxy to OAuth providers', 'proxy'),
    TopRow('lsp', (), 'Language Server Protocol management', 'lsp'),
    TopRow('setup', (), 'Interactive setup wizard', 'setup'),
    TopRow('whatsapp', (), 'Set up WhatsApp integration', 'whatsapp'),
    TopRow('whatsapp-cloud', (), 'Set up WhatsApp Business Cloud API integration', 'whatsapp_cloud'),
    TopRow('slack', (), 'Slack integration helpers (manifest generation, etc.)', 'slack'),
    TopRow('send', (), 'Send a message to a configured platform (scripts, cron jobs, CI).', 'send'),
    TopRow('login', (), None, 'login'),
    TopRow('logout', (), 'Clear authentication for an inference provider', 'logout'),
    TopRow('auth', (), 'Manage pooled provider credentials', 'auth'),
    TopRow('status', (), 'Show status of all components', 'status'),
    TopRow('pause', (), 'Emergency stop: pause cron/kanban dispatch and new gateway turns', 'pause'),
    TopRow('resume', (), 'Lift the emergency stop set by `hermes pause`', 'resume'),
    TopRow('cron', (), 'Cron job management', 'cron'),
    TopRow('webhook', (), 'Manage dynamic webhook subscriptions', 'webhook'),
    TopRow('peer', (), 'Bot-to-bot DMs across machines (peer Hermes gateways)', 'peer'),
    TopRow('portal', (), 'Set up Nous Portal (login, model pick, Tool Gateway); see also `portal info`', 'portal'),
    TopRow('kanban', (), 'Multi-profile collaboration board (tasks, links, comments)', 'kanban'),
    TopRow('project', (), 'Manage projects (named, multi-folder workspaces)', 'project'),
    TopRow('hooks', (), 'Inspect and manage shell-script hooks', 'hooks'),
    TopRow('doctor', (), 'Check configuration and dependencies', 'doctor'),
    TopRow('verify', (), "Detect a project's run recipe and smoke-test it", 'verify'),
    TopRow('security', (), 'Supply-chain audit (OSV.dev) for venv, plugins, and MCP servers', 'security'),
    TopRow('approvals', (), 'Approval-prompt tools (mine history into allowlist proposals)', 'approvals'),
    TopRow('dump', (), 'Dump setup summary for support/debugging', 'dump'),
    TopRow('debug', (), 'Debug tools — upload logs and system info for support', 'debug'),
    TopRow('backup', (), 'Back up Hermes home directory to a zip file', 'backup'),
    TopRow('checkpoints', (), 'Inspect / prune / clear ~/.hermes/checkpoints/', 'checkpoints'),
    TopRow('import', (), 'Restore a Hermes backup from a zip file', 'import_'),
    TopRow('cloud', (), 'Move this Hermes into a Hermes Cloud agent', 'cloud'),
    TopRow('config', (), 'View and edit configuration', 'config'),
    TopRow('skin', (), 'List, switch, and tweak skins', 'skin'),
    TopRow('console', (), 'Open the safe Hermes command console', 'console'),
    TopRow('pairing', (), 'Manage DM pairing codes for user authorization', 'pairing'),
    TopRow('skills', (), 'Search, install, configure, and manage skills', 'skills'),
    TopRow('bundles', (), 'Create, list, and manage skill bundles (aliases for multiple skills)', 'bundles'),
    TopRow('plugins', (), 'Manage and validate plugins', 'plugins'),
    TopRow('curator', (), 'Background skill maintenance (curator) — status, run, pause, pin', 'curator'),
    TopRow('pets', (), 'Browse, install, and select petdex animated pets', 'pets'),
    TopRow('clipboard', (), "Read this machine's clipboard (device-local)", 'clipboard'),
    TopRow('journey', ('learning', 'memory-graph'), 'Timeline of learned skills + memories over time', 'journey'),
    TopRow('memory', (), 'Configure external memory provider', 'memory'),
    TopRow('tools', (), 'Configure which tools are enabled per platform', 'tools'),
    TopRow('computer-use', (), 'Manage the Computer Use (cua-driver) backend (macOS/Windows/Linux)', 'computer_use'),
    TopRow('mcp', (), 'Manage MCP server connections', 'mcp'),
    TopRow('connectors', (), 'Manage hosted app connectors and their accounts', 'connectors'),
    TopRow('sessions', (), 'Manage session history (list, rename, export, prune, delete)', 'sessions'),
    TopRow('insights', (), 'Show usage insights and analytics', 'insights'),
    TopRow('usage', (), 'Show account rate-limit windows (the /usage block) without starting a session', 'usage'),
    TopRow('monitoring', (), 'Inspect gateway monitoring (health & diagnostics export)', 'monitoring'),
    TopRow('vault', (), 'Manage the local encrypted autofill vault (add/list/rm credentials)', 'vault'),
    TopRow('update', (), 'Update Hermes Agent to the latest version', 'update'),
    TopRow('uninstall', (), 'Uninstall Hermes Agent', 'uninstall'),
    TopRow('acp', (), 'Run Hermes Agent as an ACP (Agent Client Protocol) server', 'acp'),
    TopRow('profile', (), 'Manage profiles — multiple isolated Hermes instances', 'profile'),
    TopRow('completion', (), 'Print shell completion script (bash, zsh, or fish)', 'completion'),
    TopRow('dashboard', (), 'Start the web UI dashboard (deprecated)', 'dashboard'),
    TopRow('serve', (), 'Start the Hermes backend server (headless; powers the desktop app and remote backends)', 'serve'),
    TopRow('webapp', (), 'Open the Hermes Desktop workspace in a browser', 'webapp'),
    TopRow('desktop', ('gui',), 'Build and launch the native desktop app', 'desktop'),
    TopRow('logs', (), 'View and filter Hermes log files', 'logs'),
    TopRow('prompt-size', (), 'Show a byte breakdown of the system prompt + tool schemas', 'prompt_size'),
)

__all__ = [
    "COMMANDS",
    "ROOT",
    "Root",
    "acp",
    "approvals",
    "auth",
    "backup",
    "browser",
    "bundles",
    "chat",
    "checkpoints",
    "clipboard",
    "cloud",
    "codex_runtime",
    "completion",
    "computer_use",
    "config",
    "connectors",
    "console",
    "cron",
    "curator",
    "dashboard",
    "debug",
    "desktop",
    "doctor",
    "dump",
    "egress",
    "fallback",
    "gateway",
    "hooks",
    "import_",
    "insights",
    "journey",
    "kanban",
    "login",
    "logout",
    "logs",
    "lsp",
    "mcp",
    "memory",
    "migrate",
    "moa",
    "model",
    "monitoring",
    "pairing",
    "pause",
    "peer",
    "pets",
    "plugins",
    "portal",
    "profile",
    "project",
    "prompt_size",
    "proxy",
    "resume",
    "secrets",
    "security",
    "send",
    "serve",
    "sessions",
    "setup",
    "skills",
    "skin",
    "slack",
    "status",
    "tools",
    "uninstall",
    "update",
    "usage",
    "vault",
    "verify",
    "webapp",
    "webhook",
    "whatsapp",
    "whatsapp_cloud",
    "worktree",
]
