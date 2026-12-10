"""`hermes auth` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

NODES = (
    C(('auth',),
      help='Manage pooled provider credentials',
      arguments=(
        S(dest='auth_action'),
    )),
    C(('auth', 'add'),
      help='Add a pooled credential',
      arguments=(
        A('provider', help='Provider id (for example: anthropic, openai-codex, openrouter)'),
        A('--type', choices=['oauth', 'api-key', 'api_key'], help='Credential type to add', dest='auth_type'),
        A('--label', help='Optional display label'),
        A('--priority', type=int, help='Place the new credential at this priority (0 = tried first under fill_first); appends last when omitted'),
        A('--api-key', help='API key value (otherwise prompted securely)'),
        A('--portal-url', help='Nous portal base URL'),
        A('--inference-url', help='Nous inference base URL'),
        A('--client-id', help='OAuth client id'),
        A('--scope', help='OAuth scope override'),
        A('--no-browser', action='store_true', help='Do not auto-open a browser for OAuth login'),
        A('--browser', action='store_true', help='openai-codex only: sign in with the browser authorization-code (PKCE) flow on http://localhost:1455/auth/callback instead of the default device-code flow; falls back to device code when that port is busy (config: auth.codex_login_flow)'),
        A('--force-consent', action='store_true', help='Force the OAuth consent prompt to issue a fresh refresh token'),
        A('--timeout', type=float, help='OAuth/network timeout in seconds'),
        A('--insecure', action='store_true', help='Disable TLS verification for OAuth login'),
        A('--ca-bundle', help='Custom CA bundle for OAuth login'),
    )),
    C(('auth', 'list'),
      help='List pooled credentials',
      arguments=(
        A('provider', nargs='?', help='Optional provider filter'),
    )),
    C(('auth', 'remove'),
      help='Remove a pooled credential by index, id, or label',
      arguments=(
        A('provider', help='Provider id'),
        A('target', help='Credential index, entry id, or exact label'),
    )),
    C(('auth', 'reset'),
      help="Clear exhaustion status for a provider's credentials (all, or one target)",
      arguments=(
        A('provider', help='Provider id'),
        A('target', nargs='?', help='Optional credential index, entry id, or exact label; clears every credential when omitted'),
    )),
    C(('auth', 'priority'),
      help='Move a pooled credential to a priority (0 = tried first under fill_first)',
      arguments=(
        A('provider', help='Provider id'),
        A('target', help='Credential index, entry id, or exact label'),
        A('priority', type=int, help='New priority; others are renumbered'),
    )),
    C(('auth', 'refresh'),
      help="Refresh a pooled OAuth credential's tokens and clear its cooldown",
      arguments=(
        A('provider', help='Provider id'),
        A('target', nargs='?', help='Credential index, entry id, or exact label (required when the pool holds more than one)'),
    )),
    C(('auth', 'status'),
      help='Show auth status for a provider',
      arguments=(
        A('provider', help='Provider id'),
    )),
    C(('auth', 'logout'),
      help='Log out a provider and clear stored auth state',
      arguments=(
        A('provider', help='Provider id'),
        A('--sub', help='Target account subject ID (for multi-account providers)'),
    )),
    C(('auth', 'disconnect'),
      help='Revoke provider account access and clear local credentials',
      arguments=(
        A('provider', help='Provider id'),
        A('--sub', help='Target account subject ID (for multi-account providers)'),
    )),
    C(('auth', 'upgrade'),
      help='Sign in with a Nous account, keeping your connectors',
      arguments=(
        A('--no-browser', action='store_true', help='Do not auto-open a browser for sign-in'),
        A('--timeout', type=float, help='Network timeout in seconds'),
    )),
)
