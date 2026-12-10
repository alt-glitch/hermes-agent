"""`hermes chat` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import SUPPRESS, A, C, H

NODES = (
    C(('chat',),
      help='Interactive chat with the agent',
      description='Start an interactive chat session with Hermes Agent',
      groups=(False, ),
      arguments=(
        A('-q', '--query', help='Query to run. On a real TTY the prompt seeds an interactive session (submitted literally as the first turn); combined with --oneshot or -Q, or on a non-TTY, it answers and exits.', mutex=1),
        A('--query-file', help="Read the single query from a file instead of the command line ('-' reads stdin). Safe for arbitrary text: nothing is shell-interpreted, so quotes, $(...), and backticks are preserved verbatim. Mutually exclusive with -q.", metavar='PATH', mutex=1),
        A('--oneshot', action='store_true', help='With -q/--query-file: answer the query and exit (legacy single-query behavior) instead of seeding an interactive session. Implied on non-TTY stdio and by -Q/--quiet.', dest='oneshot_exit'),
        A('--image', help='Optional local image path to attach to a single query'),
        A('-m', '--model', default=SUPPRESS, help='Model to use (e.g., anthropic/claude-sonnet-4)'),
        A('-t', '--toolsets', default=SUPPRESS, help='Comma-separated toolsets to enable'),
        A('--reasoning', default=SUPPRESS, help='Reasoning effort for this session: none, minimal, low, medium, high, xhigh, max, or ultra. Overrides agent.reasoning_effort for this run only (same levels as the /reasoning slash command).', metavar='LEVEL'),
        A('-s', '--skills', action='append', default=SUPPRESS, help='Preload one or more skills for the session (repeat flag or comma-separate)'),
        A('--provider', default=SUPPRESS, help='Inference provider (default: auto). Built-in or a user-defined name from `providers:` in config.yaml.'),
        A('--base-url', default=SUPPRESS, help='OpenAI-compatible endpoint for --provider custom (e.g. http://127.0.0.1:8000/v1).', metavar='URL'),
        A('--api-key', default=SUPPRESS, help='API key for this launch only; not persisted.', metavar='KEY'),
        A('-v', '--verbose', action='store_true', default=SUPPRESS, help='Verbose output'),
        A('-Q', '--quiet', action='store_true', help='Quiet mode for programmatic use: suppress banner, spinner, and tool previews. Only output the final response and session info.'),
        A('--format', default='text', choices=['text', 'stream-json'], help="Output format for single-query mode (-q). 'text' prints the final response as plain text (default). 'stream-json' emits newline-delimited JSON events (JSONL), implies --quiet, and cannot be combined with --tui.", dest='output_format'),
        A('--resume', '-r', default=SUPPRESS, help="Resume a previous session by ID (shown on exit), or 'latest' for the most recent session", metavar='SESSION_ID'),
        A('--no-restore-cwd', action='store_true', default=SUPPRESS, help="Don't cd into a resumed session's recorded working directory."),
        A('--in', default=SUPPRESS, help="Change into DIR before starting or resuming (scopes '--resume latest' / -c lookups to DIR's workspace).", metavar='DIR', dest='in_dir'),
        A('--continue', '-c', nargs='?', const=True, default=SUPPRESS, help='Resume a session by name, or the most recent if no name given', metavar='SESSION_NAME', dest='continue_last'),
        A('--create-if-missing', action='store_true', default=SUPPRESS, help="With -c/--continue <name>: if no session matches the name, create a new session with that title and proceed (instead of failing with a not-found error). Programmatic callers that want 'send to this named thread, making it if needed'."),
        A('--worktree', '-w', action='store_true', default=SUPPRESS, help='Run in an isolated git worktree (for parallel agents on the same repo)'),
        A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve any unseen shell hooks declared in config.yaml without a TTY prompt (see also HERMES_ACCEPT_HOOKS env var and hooks_auto_accept: in config.yaml).'),
        A('--checkpoints', action='store_true', default=SUPPRESS, help='Enable filesystem checkpoints before destructive file operations (use /rollback to restore)'),
        A('--max-turns', type=int, help='Maximum tool-calling iterations per conversation turn (default: unlimited, or agent.max_turns in config)', metavar='N'),
        A('--run-budget', type=float, help="Optional wall-clock budget in seconds for each conversation run. At 80%% elapsed the agent gets a one-time wrap-up notice, and implicit provider stale timeouts are capped to the remaining budget so one hung call can't consume the run. Unset = off. Also configurable as agent.run_budget_seconds in config.yaml. Intended for one-shot/eval invocations with a hard ceiling.", metavar='SECONDS'),
        A('--yolo', action='store_true', default=SUPPRESS, help='Bypass all dangerous command approval prompts (use at your own risk)'),
        A('--pass-session-id', action='store_true', default=SUPPRESS, help="Include the session ID in the agent's system prompt"),
        A('--ignore-user-config', action='store_true', default=SUPPRESS, help=H('Ignore {home}/config.yaml and fall back to built-in defaults (credentials in .env are still loaded). Useful for isolated CI runs, reproduction, and third-party integrations.')),
        A('--ignore-rules', action='store_true', default=SUPPRESS, help='Skip auto-injection of AGENTS.md, SOUL.md, .cursorrules, memory, and preloaded skills. Combine with --ignore-user-config for a fully isolated run.'),
        A('--safe-mode', action='store_true', default=SUPPRESS, help='Troubleshooting mode: disable ALL customizations — user config, AGENTS.md/memory injection, plugins, and MCP servers (implies --ignore-user-config and --ignore-rules). Use to isolate whether a problem comes from your setup or from Hermes itself.'),
        A('--source', help="Session source tag for filtering (default: cli). Use 'tool' for third-party integrations that should not appear in user session lists."),
        A('--tui', action='store_true', default=SUPPRESS, help='Launch the modern TUI instead of the classic REPL'),
        A('--native', '--tui-native', action='store_true', default=SUPPRESS, help='Use native terminal scrollback and disable mouse tracking', dest='tui_native'),
        A('--cli', action='store_true', default=SUPPRESS, help='Force the classic prompt_toolkit REPL (overrides display.interface=tui)'),
        A('--dev', action='store_true', default=SUPPRESS, help='With --tui: run TypeScript sources via tsx (skip dist build)', dest='tui_dev'),
    )),
)
