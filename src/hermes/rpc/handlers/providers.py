"""The profile's sign-ins. Reads never seed a pool or refresh a credential.

The login itself belongs to model.credentials.signin, as it does for the CLI. Expose its next
interaction without forwarding the terminal transcript (which may include sensitive data).
A client can answer or cancel only the attempt that it opened on this connection.
"""

import logging
import secrets
import time
from typing import TYPE_CHECKING, Literal, assert_never

from hermes.core import fs
from hermes.core.home import Home, account_home
from hermes.model.credentials import signin, singletons
from hermes.model.credentials.login import Console, handoff, nous, transport
from hermes.model.credentials.oauth import system_keychain
from hermes.model.credentials.seed import Sources
from hermes.model.credentials.store import AuthStore, RowStatus
from hermes.model.custom_endpoints import discover
from hermes.model.views import borrowed, inventory
from hermes.plugins import signin as plugin_signin
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers
from hermes.tools.preview import app_title

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services

log = logging.getLogger(__name__)

type Flow = Literal["pkce", "device_code", "external"]
_CARDS: dict[str, tuple[str, Flow, str]] = {
    "nous": ("Nous Portal", "device_code", "https://portal.nousresearch.com"),
    "openai-codex": ("ChatGPT or Codex Subscription", "device_code", "https://platform.openai.com/docs"),
    "qwen-oauth": ("Qwen (legacy Qwen CLI login, discontinued)", "external", "https://github.com/QwenLM/qwen-code"),
    "minimax-oauth": ("MiniMax (OAuth)", "device_code", "https://www.minimax.io"),
    "xai-oauth": ("xAI Grok OAuth (SuperGrok / Premium+)", "device_code",
                  "https://hermes-agent.nousresearch.com/docs/guides/xai-grok-oauth"),
    "anthropic": ("Anthropic Account", "pkce", "https://docs.claude.com/en/api/getting-started"),
    "claude-code": ("Claude Code", "external", "https://docs.claude.com/en/docs/claude-code"),
    "openrouter": ("OpenRouter", "pkce", "https://openrouter.ai"),
}


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PROVIDERS_ACCOUNTS)(accounts)
    handlers.add(m.PROVIDERS_DISCONNECT)(disconnect)
    handlers.add(m.PROVIDERS_LOGIN)(login)
    handlers.add(m.PROVIDERS_POLL)(poll)
    handlers.add(m.PROVIDERS_ANSWER)(answer)
    handlers.add(m.PROVIDERS_CANCEL)(cancel)
    handlers.add(m.ENDPOINTS_PROBE)(probe)


def _sources(home: Home) -> Sources:
    env = config_files.environ(home)
    return Sources(env, config_files.read(home).merged, home.path, account_home(env), system_keychain())


def _accounts(home: Home) -> m.ProviderAccounts:
    sources = _sources(home)
    auth = AuthStore.at(home.path).read()
    if auth.corrupt:
        raise Fail("conflict", "Cannot read auth.json. Restore the file before changing accounts.")
    views = {v.id: v for v in inventory(home.path, sources.config, sources.environ).providers}
    external = borrowed(sources.config, sources.environ)
    prefix = "hermes" if home.profile.is_default else f"hermes -p {home.profile.name}"
    entries = []
    for provider, (name, flow, docs) in _CARDS.items():
        command = f"{prefix} auth add {provider}"
        state = auth.provider_state(provider)
        view = views.get(provider)
        connected = bool(view and view.usable)
        free = provider == "nous" and singletons.is_guest(state)
        inherited = provider in auth.lent.logins or provider in auth.lent.pools
        local = ((state is not None and provider not in auth.lent.logins)
                 or (bool(auth.rows(provider)) and provider not in auth.lent.pools))
        hint = None
        if provider == "claude-code":
            connected, command = "anthropic" in external, "claude setup-token"
            hint = "Managed by Claude Code. Run claude auth logout to remove it."
        elif provider == "qwen-oauth":
            connected, command = "qwen-oauth" in external or connected, f"{prefix} model"
            hint = "Managed by Qwen CLI. Remove the login there."
        elif provider == "anthropic":
            own_file = singletons.hermes_pkce_login(sources) is not None
            now_ms = time.time() * 1000
            rows = [row for row in auth.rows(provider) if row.owned_oauth and row.secret
                    and row.status != RowStatus.DEAD and (row.refresh_token
                    or not isinstance(expiry := row.raw.get("expires_at_ms"), int | float) or expiry > now_ms)]
            connected = own_file or bool(rows)
            local = own_file or bool(rows and provider not in auth.lent.pools)
            if not connected and any(sources.env(key) for key in ("ANTHROPIC_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")):
                connected = True
                hint = "Remove the token in Keys."
        elif provider == "openrouter":
            connected = any(row.source == "manual:openrouter_pkce" and row.secret and row.status != RowStatus.DEAD
                            for row in auth.rows(provider))
        elif view and view.source.startswith("env:"):
            hint = "Remove the API key in Keys."
        if hint is None and inherited and not local:
            hint = "Signed in through the default profile. Disconnect it there."
        entries.append(m.ProviderAccount(
            id=provider, name=name, flow=flow, logged_in=connected, free_tier=free, disconnectable=hint is None,
            disconnect_command=None, disconnect_hint=hint, cli_command=command, docs_url=docs))
    for found in plugin_signin.accounts(home, sources.environ):
        provider = found.declared.id
        rows = auth.rows(provider)
        try:
            shown = plugin_signin.status(found, plugin_signin.credentials(row.raw for row in rows))
        except plugin_signin.SignInError as error:
            log.warning("%s", error)
            shown = None
        entries.append(m.ProviderAccount(
            id=provider, name=found.declared.label, flow="pkce",
            logged_in=shown.logged_in if shown is not None else any(row.secret for row in rows), free_tier=False,
            disconnectable=True, disconnect_command=None, disconnect_hint=None,
            cli_command=f"{prefix} auth add {provider}", docs_url=None))
    return m.ProviderAccounts(accounts=tuple(entries))


def _plugin_disconnect(home: Home, found: plugin_signin.Found) -> None:
    """A plugin provider's sign-out with revocation (`main`'s accounts card "Disconnect"); the rows it names go."""
    store = AuthStore.at(home.path)
    try:
        done = plugin_signin.sign_out(found, plugin_signin.credentials(row.raw for row in store.read().rows(
            found.declared.id)), revoke=True, account="")
    except plugin_signin.SignInError as error:
        raise Fail("conflict", str(error)) from None
    removed = set(done.removed) if done is not None else set()
    if removed:
        store.transact(lambda document: _drop_rows(document, found.declared.id, removed))


def _drop_rows(document: dict[str, object], provider: str, removed: set[str]) -> bool:
    pools = document.get("credential_pool")
    rows = pools.get(provider) if isinstance(pools, dict) else None
    if not isinstance(rows, list) or not isinstance(pools, dict):
        return False
    kept = [row for row in rows if not (isinstance(row, dict) and row.get("id") in removed)]
    pools[provider] = kept
    return len(kept) != len(rows)


def accounts(call: Call[Services], params: m.Empty) -> m.ProviderAccounts:
    return _accounts(call.services.home)


def disconnect(call: Call[Services], params: m.ProviderRef) -> m.ProviderAccounts:
    home = call.services.home
    account = next((a for a in _accounts(home).accounts if a.id == params.id), None)
    if account is None:
        raise Fail("invalid_params", "Unknown sign-in provider.", path="$.id")
    if not account.logged_in or not account.disconnectable or account.free_tier:
        raise Fail("conflict", account.disconnect_hint or "No account is connected.")
    plugin = next((f for f in plugin_signin.accounts(home, _sources(home).environ) if f.declared.id == params.id),
                  None)
    if plugin is not None:
        _plugin_disconnect(home, plugin)
        config_files.changed(call.services, "auth")
        return _accounts(home)
    try:
        cleared = AuthStore.at(home.path).clear_login(params.id, oauth_only=params.id in ("anthropic", "openrouter"))
        if params.id == "anthropic":
            path = home.path / ".anthropic_oauth.json"
            if path.is_file():
                path.unlink()
                cleared = True
    except fs.LockTimeout:
        raise Fail("busy", "Another program is changing credentials. Retry.") from None
    except (fs.CorruptFile, OSError):
        raise Fail("conflict", "Unable to remove this profile's credentials.") from None
    if not cleared:
        raise Fail("conflict", "No stored credentials were removed.")
    config_files.changed(call.services, "auth")
    return _accounts(home)


def login(call: Call[Services], params: m.LoginStart) -> m.LoginProgress:
    plugin = None if params.id in _CARDS else next(
        (f for f in plugin_signin.accounts(call.services.home, _sources(call.services.home).environ)
         if f.declared.id == params.id), None)
    if plugin is None and (params.id not in _CARDS or _CARDS[params.id][1] == "external"):
        raise Fail("invalid_params", "This provider has no in-app sign-in.", path="$.id")
    if params.upgrade and params.id != "nous":
        raise Fail("invalid_params", "Only Nous has a free tier.", path="$.upgrade")
    if params.step_up and (params.id != "nous" or params.upgrade):
        raise Fail("invalid_params", "Only a signed-in Nous account can allow Remote Spending.", path="$.step_up")
    connection, home = call.connection, call.services.home
    sources = _sources(home)
    options = signin.SignInOptions(open_browser=False, import_shared=signin.SharedLogin.SKIP)
    console = Console(environ=sources.environ, open_url=lambda _: False)
    with connection.lock:
        if connection.closed:
            raise Fail("conflict", "Connection closed.")
        if connection.login and connection.login[1].progress().kind not in signin.TERMINAL:
            raise Fail("busy", "Finish or cancel the active sign-in first.")
        token = secrets.token_urlsafe(24)
        if params.step_up:
            attempt = _step_up(AuthStore.at(home.path), sources, console)
        elif params.id == "nous":
            attempt = signin.begin_desktop_nous(AuthStore.at(home.path), sources, console, upgrade=params.upgrade,
                                                post=transport)
        else:
            attempt = signin.begin(params.id, AuthStore(home.path / "auth.json"), sources, options, console=console,
                                   flow=plugin_signin.flow(plugin) if plugin is not None else None)
        connection.login = (token, attempt)
    return _progress(token, attempt, home)


def _step_up(store: AuthStore, sources: Sources, console: Console) -> signin.Attempt:
    """main's `step_up_nous_billing_scope`: the device flow again on the login's own Portal, client and inference
    URL, asking for its scopes plus `billing:manage`; the new login replaces the old one when it lands."""
    held = store.read().provider_state("nous") or {}
    if not held.get("access_token") or singletons.is_guest(held):
        raise Fail("conflict", "Sign in to Nous before allowing Remote Spending.")
    prior = [scope for scope in str(held.get("scope") or "").split() if scope] or [nous.INVOKE]
    options = signin.SignInOptions(
        open_browser=False, import_shared=signin.SharedLogin.SKIP,
        scope=nous.install_scope(" ".join(dict.fromkeys([*prior, nous.BILLING])), sources.environ),
        portal_url=str(held.get("portal_base_url") or ""), inference_url=str(held.get("inference_base_url") or ""),
        client_id=str(held.get("client_id") or ""))
    return signin.begin("nous", store, sources, options, console=console)


def _remote_spending(home: Home) -> bool:
    """Whether the stored Nous login holds `billing:manage` (main's step-up `granted`)."""
    held = AuthStore.at(home.path).read().provider_state("nous") or {}
    return nous.BILLING in nous.scopes(held.get("scope"))


def _attempt(call: Call[Services], token: str) -> signin.Attempt:
    login = call.connection.login
    if login is None or login[0] != token:
        raise Fail("not_found", "Sign-in has ended. Start again.")
    return login[1]


def poll(call: Call[Services], params: m.LoginRef) -> m.LoginProgress:
    return _progress(params.attempt, _attempt(call, params.attempt), call.services.home)


def answer(call: Call[Services], params: m.LoginAnswer) -> m.LoginProgress:
    with call.connection.lock:
        attempt = _attempt(call, params.attempt)
        if not isinstance(attempt.progress(), signin.AwaitingAnswer):
            raise Fail("conflict", "This sign-in is not waiting for an answer.")
        attempt.answer(params.answer)
    return m.LoginProgress(attempt=params.attempt, step=m.LoginWorking())


def cancel(call: Call[Services], params: m.LoginRef) -> m.Ok:
    with call.connection.lock:
        _attempt(call, params.attempt).cancel()
        call.connection.login = None
    return m.Ok()


# A terminal diagnostic can contain the whole response, including a service's
# echo of the pasted code. Match on known reasons only. Even an unknown code
# may itself be arbitrary text from the service.
_REMEDIES = {
    ("openai-codex", "codex_rate_limited"): "OpenAI is limiting requests. Wait a minute before trying again.",
    ("openrouter", "openrouter_token_exchange_denied"):
        "OpenRouter rejected that code. Request a new one and use it once within 10 minutes.",
    ("openrouter", "openrouter_token_exchange_failed"):
        "OpenRouter could not exchange the code for a key. Retry with a new code.",
    ("openrouter", "openrouter_callback_bind_failed"):
        "Hermes could not open a local callback for OpenRouter. Check local network permissions or use an API key.",
    ("anthropic", "unfinished"):
        "Start again and paste the full code from the new Anthropic sign-in page.",
    ("xai-oauth", "xai_discovery_untrusted"):
        "The sign-in address was outside the trusted xAI domains. Check your network before retrying.",
    ("minimax-oauth", "state_mismatch"):
        "The MiniMax response did not match this request. Close the old page and restart sign-in.",
    ("nous", "invalid_client"): "Nous did not recognize this version of Hermes. Check for an update.",
    ("nous", "invalid_grant"): "Nous did not accept that code. Retry with a new code.",
    ("nous", "ValueError"):
        "Check the Nous login and Portal in the profile that owns this account before retrying.",
}


def _failure(provider: str, phase: signin.Denied | signin.Expired | signin.Failed | signin.Cancelled) -> str:
    name = _CARDS[provider][0]
    if isinstance(phase, signin.Denied):
        return f"{name} sign-in was declined. Retry and approve the request in your browser."
    if isinstance(phase, signin.Expired):
        return f"The {name} sign-in link expired. Retry and finish the browser step within a few minutes."
    if isinstance(phase, signin.Cancelled):
        return f"{name} sign-in was cancelled."
    code = phase.failure.code
    if code in ("not_saved", "CorruptFile", "LockTimeout", "PermissionError"):
        return f"Hermes could not save the {name} login. Check this profile's auth.json and file permissions."
    return _REMEDIES.get((provider, code), f"{name} sign-in did not finish. Check your connection and retry.")


def _progress(token: str, attempt: signin.Attempt, home: Home) -> m.LoginProgress:
    phase = attempt.progress()
    step: m.LoginStep
    match phase:
        case signin.Working():
            step = m.LoginWorking()
        case signin.AwaitingBrowser():
            step = m.LoginBrowser(url=phase.url, code=None, expires_at=phase.expires_at)
        case signin.Polling():
            step = m.LoginBrowser(url=phase.url, code=phase.user_code, expires_at=phase.expires_at)
        case signin.AwaitingAnswer():
            step = m.LoginQuestion(url=phase.url, question=phase.question, secret=phase.secret)
        case signin.Done():
            outcome = phase.signed_in.transfer
            transfer = None if outcome is None else m.LoginTransfer(
                lines=tuple(handoff.lines(outcome, app_title)), dropped_toolkits=outcome.dropped,
                probably_moved=outcome.probably_moved)
            step = m.LoginDone(label=phase.signed_in.label, transfer=transfer,
                               remote_spending=_remote_spending(home) if attempt.provider == "nous" else None)
        case signin.Denied() | signin.Expired() | signin.Failed() | signin.Cancelled():
            step = m.LoginFailure(reason=phase.kind.value, message=_failure(attempt.provider, phase))
        case _:
            assert_never(phase)
    return m.LoginProgress(attempt=token, step=step)


def probe(call: Call[Services], params: m.ProbeEndpoint) -> m.EndpointModels:
    try:
        url, models = discover(params.base_url, params.api_key.strip(), params.api_mode, config_files.environ(),
                               model=params.model)
    except ValueError as error:
        raise Fail("invalid_params", str(error), path="$.base_url") from None
    return m.EndpointModels(base_url=url, models=models)
