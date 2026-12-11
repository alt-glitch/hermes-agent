"""`hermes auth`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S


class Auth(Args):
    auth_action: Annotated[str | None, S(dest='auth_action')]


class AuthAdd(Args):
    provider: Annotated[str, A('provider', help='Provider id (for example: anthropic, openai-codex, openrouter)')]
    auth_type: Annotated[str | None, A('--type', choices=['oauth', 'api-key', 'api_key'], help='Credential type to add', dest='auth_type')]
    label: Annotated[str | None, A('--label', help='Optional display label')]
    priority: Annotated[int | None, A('--priority', type=int, help='Place the new credential at this priority (0 = tried first under fill_first); appends last when omitted')]
    api_key: Annotated[str | None, A('--api-key', help='API key value (otherwise prompted securely)')]
    portal_url: Annotated[str | None, A('--portal-url', help='Nous portal base URL')]
    inference_url: Annotated[str | None, A('--inference-url', help='Nous inference base URL')]
    client_id: Annotated[str | None, A('--client-id', help='OAuth client id')]
    scope: Annotated[str | None, A('--scope', help='OAuth scope override')]
    no_browser: Annotated[bool, A('--no-browser', action='store_true', help='Do not auto-open a browser for OAuth login')]
    browser: Annotated[bool, A('--browser', action='store_true', help='openai-codex only: sign in with the browser authorization-code (PKCE) flow on http://localhost:1455/auth/callback instead of the default device-code flow; falls back to device code when that port is busy (config: auth.codex_login_flow)')]
    force_consent: Annotated[bool, A('--force-consent', action='store_true', help='Force the OAuth consent prompt to issue a fresh refresh token')]
    timeout: Annotated[float | None, A('--timeout', type=float, help='OAuth/network timeout in seconds')]
    insecure: Annotated[bool, A('--insecure', action='store_true', help='Disable TLS verification for OAuth login')]
    ca_bundle: Annotated[str | None, A('--ca-bundle', help='Custom CA bundle for OAuth login')]


class AuthList(Args):
    provider: Annotated[str | None, A('provider', nargs='?', help='Optional provider filter')]


class AuthRemove(Args):
    provider: Annotated[str, A('provider', help='Provider id')]
    target: Annotated[str, A('target', help='Credential index, entry id, or exact label')]


class AuthReset(Args):
    provider: Annotated[str, A('provider', help='Provider id')]
    target: Annotated[str | None, A('target', nargs='?', help='Optional credential index, entry id, or exact label; clears every credential when omitted')]


class AuthPriority(Args):
    provider: Annotated[str, A('provider', help='Provider id')]
    target: Annotated[str, A('target', help='Credential index, entry id, or exact label')]
    priority: Annotated[int, A('priority', type=int, help='New priority; others are renumbered')]


class AuthRefresh(Args):
    provider: Annotated[str, A('provider', help='Provider id')]
    target: Annotated[str | None, A('target', nargs='?', help='Credential index, entry id, or exact label (required when the pool holds more than one)')]


class AuthStatus(Args):
    provider: Annotated[str, A('provider', help='Provider id')]


class AuthLogout(Args):
    provider: Annotated[str, A('provider', help='Provider id')]
    sub: Annotated[str | None, A('--sub', help='Target account subject ID (for multi-account providers)')]


class AuthDisconnect(Args):
    provider: Annotated[str, A('provider', help='Provider id')]
    sub: Annotated[str | None, A('--sub', help='Target account subject ID (for multi-account providers)')]


class AuthUpgrade(Args):
    no_browser: Annotated[bool, A('--no-browser', action='store_true', help='Do not auto-open a browser for sign-in')]
    timeout: Annotated[float | None, A('--timeout', type=float, help='Network timeout in seconds')]


NODES = (
    C(('auth',),
      handler='hermes.cli.commands.auth:auth',
      help='Manage pooled provider credentials',
      arguments=Auth),
    C(('auth', 'add'),
      handler='hermes.cli.commands.auth:auth_add',
      help='Add a pooled credential',
      arguments=AuthAdd),
    C(('auth', 'list'),
      handler='hermes.cli.commands.auth:auth_list',
      help='List pooled credentials',
      arguments=AuthList),
    C(('auth', 'remove'),
      handler='hermes.cli.commands.auth:auth_remove',
      help='Remove a pooled credential by index, id, or label',
      arguments=AuthRemove),
    C(('auth', 'reset'),
      handler='hermes.cli.commands.auth:auth_reset',
      help="Clear exhaustion status for a provider's credentials (all, or one target)",
      arguments=AuthReset),
    C(('auth', 'priority'),
      handler='hermes.cli.commands.auth:auth_priority',
      help='Move a pooled credential to a priority (0 = tried first under fill_first)',
      arguments=AuthPriority),
    C(('auth', 'refresh'),
      handler='hermes.cli.commands.auth:auth_refresh',
      help="Refresh a pooled OAuth credential's tokens and clear its cooldown",
      arguments=AuthRefresh),
    C(('auth', 'status'),
      handler='hermes.cli.commands.auth:auth_status',
      help='Show auth status for a provider',
      arguments=AuthStatus),
    C(('auth', 'logout'),
      handler='hermes.cli.commands.auth:auth_logout',
      help='Log out a provider and clear stored auth state',
      arguments=AuthLogout),
    C(('auth', 'disconnect'),
      handler='hermes.cli.commands.auth:auth_disconnect',
      help='Revoke provider account access and clear local credentials',
      arguments=AuthDisconnect),
    C(('auth', 'upgrade'),
      handler='hermes.cli.commands.auth:auth_upgrade',
      help='Sign in with a Nous account, keeping your connectors',
      arguments=AuthUpgrade),
)
