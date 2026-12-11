"""`hermes chat`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import SUPPRESS, A, Args, C, H


class Chat(Args):
    query: Annotated[str | None, A('-q', '--query', help='Query to run. On a real TTY the prompt seeds an interactive session (submitted literally as the first turn); combined with --oneshot or -Q, or on a non-TTY, it answers and exits.', mutex=1)]
    query_file: Annotated[str | None, A('--query-file', help="Read the single query from a file instead of the command line ('-' reads stdin). Safe for arbitrary text: nothing is shell-interpreted, so quotes, $(...), and backticks are preserved verbatim. Mutually exclusive with -q.", metavar='PATH', mutex=1)]
    oneshot_exit: Annotated[bool, A('--oneshot', action='store_true', help='With -q/--query-file: answer the query and exit (legacy single-query behavior) instead of seeding an interactive session. Implied on non-TTY stdio and by -Q/--quiet.', dest='oneshot_exit')]
    image: Annotated[str | None, A('--image', help='Optional local image path to attach to a single query')]
    model: Annotated[str | None, A('-m', '--model', default=SUPPRESS, help='Model to use (e.g., anthropic/claude-sonnet-4)')]
    toolsets: Annotated[str | None, A('-t', '--toolsets', default=SUPPRESS, help='Comma-separated toolsets to enable')]
    reasoning: Annotated[str | None, A('--reasoning', default=SUPPRESS, help='Reasoning effort for this session: none, minimal, low, medium, high, xhigh, max, or ultra. Overrides agent.reasoning_effort for this run only (same levels as the /reasoning slash command).', metavar='LEVEL')]
    skills: Annotated[list[str] | None, A('-s', '--skills', action='append', default=SUPPRESS, help='Preload one or more skills for the session (repeat flag or comma-separate)')]
    provider: Annotated[str | None, A('--provider', default=SUPPRESS, help='Inference provider (default: auto). Built-in or a user-defined name from `providers:` in config.yaml.')]
    base_url: Annotated[str | None, A('--base-url', default=SUPPRESS, help='OpenAI-compatible endpoint for --provider custom (e.g. http://127.0.0.1:8000/v1).', metavar='URL')]
    api_key: Annotated[str | None, A('--api-key', default=SUPPRESS, help='API key for this launch only; not persisted.', metavar='KEY')]
    verbose: Annotated[bool | None, A('-v', '--verbose', action='store_true', default=SUPPRESS, help='Verbose output')]
    quiet: Annotated[bool, A('-Q', '--quiet', action='store_true', help='Quiet mode for programmatic use: suppress banner, spinner, and tool previews. Only output the final response and session info.')]
    output_format: Annotated[str, A('--format', default='text', choices=['text', 'stream-json'], help="Output format for single-query mode (-q). 'text' prints the final response as plain text (default). 'stream-json' emits newline-delimited JSON events (JSONL), implies --quiet, and cannot be combined with --tui.", dest='output_format')]
    resume: Annotated[str | None, A('--resume', '-r', default=SUPPRESS, help="Resume a previous session by ID (shown on exit), or 'latest' for the most recent session", metavar='SESSION_ID')]
    no_restore_cwd: Annotated[bool | None, A('--no-restore-cwd', action='store_true', default=SUPPRESS, help="Don't cd into a resumed session's recorded working directory.")]
    in_dir: Annotated[str | None, A('--in', default=SUPPRESS, help="Change into DIR before starting or resuming (scopes '--resume latest' / -c lookups to DIR's workspace).", metavar='DIR', dest='in_dir')]
    continue_last: Annotated[str | bool | None, A('--continue', '-c', nargs='?', const=True, default=SUPPRESS, help='Resume a session by name, or the most recent if no name given', metavar='SESSION_NAME', dest='continue_last')]
    create_if_missing: Annotated[bool | None, A('--create-if-missing', action='store_true', default=SUPPRESS, help="With -c/--continue <name>: if no session matches the name, create a new session with that title and proceed (instead of failing with a not-found error). Programmatic callers that want 'send to this named thread, making it if needed'.")]
    worktree: Annotated[bool | None, A('--worktree', '-w', action='store_true', default=SUPPRESS, help='Run in an isolated git worktree (for parallel agents on the same repo)')]
    accept_hooks: Annotated[bool | None, A('--accept-hooks', action='store_true', default=SUPPRESS, help='Auto-approve any unseen shell hooks declared in config.yaml without a TTY prompt (see also HERMES_ACCEPT_HOOKS env var and hooks_auto_accept: in config.yaml).')]
    checkpoints: Annotated[bool | None, A('--checkpoints', action='store_true', default=SUPPRESS, help='Enable filesystem checkpoints before destructive file operations (use /rollback to restore)')]
    max_turns: Annotated[int | None, A('--max-turns', type=int, help='Maximum tool-calling iterations per conversation turn (default: unlimited, or agent.max_turns in config)', metavar='N')]
    run_budget: Annotated[float | None, A('--run-budget', type=float, help="Optional wall-clock budget in seconds for each conversation run. At 80%% elapsed the agent gets a one-time wrap-up notice, and implicit provider stale timeouts are capped to the remaining budget so one hung call can't consume the run. Unset = off. Also configurable as agent.run_budget_seconds in config.yaml. Intended for one-shot/eval invocations with a hard ceiling.", metavar='SECONDS')]
    yolo: Annotated[bool | None, A('--yolo', action='store_true', default=SUPPRESS, help='Bypass all dangerous command approval prompts (use at your own risk)')]
    pass_session_id: Annotated[bool | None, A('--pass-session-id', action='store_true', default=SUPPRESS, help="Include the session ID in the agent's system prompt")]
    ignore_user_config: Annotated[bool | None, A('--ignore-user-config', action='store_true', default=SUPPRESS, help=H('Ignore {home}/config.yaml and fall back to built-in defaults (credentials in .env are still loaded). Useful for isolated CI runs, reproduction, and third-party integrations.'))]
    ignore_rules: Annotated[bool | None, A('--ignore-rules', action='store_true', default=SUPPRESS, help='Skip auto-injection of AGENTS.md, SOUL.md, .cursorrules, memory, and preloaded skills. Combine with --ignore-user-config for a fully isolated run.')]
    safe_mode: Annotated[bool | None, A('--safe-mode', action='store_true', default=SUPPRESS, help='Troubleshooting mode: disable ALL customizations — user config, AGENTS.md/memory injection, plugins, and MCP servers (implies --ignore-user-config and --ignore-rules). Use to isolate whether a problem comes from your setup or from Hermes itself.')]
    source: Annotated[str | None, A('--source', help="Session source tag for filtering (default: cli). Use 'tool' for third-party integrations that should not appear in user session lists.")]
    tui: Annotated[bool | None, A('--tui', action='store_true', default=SUPPRESS, help='Launch the modern TUI instead of the classic REPL')]
    tui_native: Annotated[bool | None, A('--native', '--tui-native', action='store_true', default=SUPPRESS, help='Use native terminal scrollback and disable mouse tracking', dest='tui_native')]
    cli: Annotated[bool | None, A('--cli', action='store_true', default=SUPPRESS, help='Force the classic prompt_toolkit REPL (overrides display.interface=tui)')]
    tui_dev: Annotated[bool | None, A('--dev', action='store_true', default=SUPPRESS, help='With --tui: run TypeScript sources via tsx (skip dist build)', dest='tui_dev')]


NODES = (
    C(('chat',),
      handler='hermes.cli.commands.chat:main',
      config_free=True,
      help='Interactive chat with the agent',
      description='Start an interactive chat session with Hermes Agent',
      groups=(False, ),
      arguments=Chat),
)
