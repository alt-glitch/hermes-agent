"""`hermes auth status|logout|disconnect|refresh|upgrade`, `hermes logout`, and what `hermes auth remove`
cleans up beyond the row (the source a removed row came from).

`status` reads; it never refreshes a token or writes the store, except where `main` does: Nous and
Qwen renew a due token while reporting, and the pools of the single-use providers are brought in line
with their sources first.
"""

import os
import sys
import time
from collections.abc import Callable, Mapping
from typing import Any

from hermes.cli.commands.auth import pool as pool
from hermes.cli.commands.auth.pool import Exit
from hermes.core.config.store import ConfigStore, Unreadable
from hermes.model.credentials import providers as known
from hermes.model.credentials.store import PoolRow
from hermes.plugins import signin

OPENROUTER_URL = "https://openrouter.ai/api/v1"
NOT_SIGNED_IN = (
    "You're not signed in. Free inference and connectors are always on. "
    "Run `hermes auth` to sign in with a Nous account."
)
# Providers and commands that left `main`'s core for plugins: (label, plugin).
LEFT_CORE = {
    **dict.fromkeys(
        (
            "copilot",
            "github-copilot",
            "github-models",
            "github-model",
            "github",
            "copilot-acp",
            "github-copilot-acp",
            "copilot-acp-agent",
        ),
        ("GitHub Copilot", "github-copilot"),
    ),
    **dict.fromkeys(
        (
            "gemini",
            "google",
            "google-gemini",
            "google-ai-studio",
            "google-ai-ultra",
            "google-account",
            "solstice",
            "solstice-oauth",
        ),
        ("Google (Gemini & Google AI Ultra)", "google"),
    ),
}
MOVED_AUTH_CLI = {"spotify": ("Spotify", "spotify")}
STATUS_KEYS = ("auth_type", "client_id", "redirect_uri", "scope", "expires_at", "api_base_url")
SINGLE_USE = frozenset({"nous", "openai-codex", "xai-oauth", "anthropic"})


def left_core_hint(provider: str) -> str:
    found = LEFT_CORE.get(provider.strip().lower())
    if found is None:
        return ""
    label, plugin = found
    return f"{label} moved out of core into the '{plugin}' plugin: install it with `hermes plugins install {plugin}`."


def moved_auth_hint(action: str, provider: str) -> str:
    found = MOVED_AUTH_CLI.get(provider)
    if found is None:
        return ""
    label, plugin = found
    old = " ".join(p for p in ("hermes auth", action, provider) if p)
    return (
        f"{label} moved out of core into the '{plugin}' plugin: `{old}` is now `hermes {provider} {action or 'login'}`."
        f" Install it with: `hermes plugins install {plugin}`."
    )


# status ---------------------------------------------------------------------------------------


def status(auth: pool.Auth, args: pool.Args) -> None:
    from hermes.cli.commands.auth import logins as _auth_logins

    provider = pool.typed(auth, getattr(args, "provider", "") or "")
    if not provider:
        raise Exit("Provider is required. Example: `hermes auth status nous`.")
    if moved := moved_auth_hint("status", provider):
        raise Exit(moved)
    if (found := pool.plugin_provider(auth, provider)) is not None and found.declared.status is not None:
        try:
            shown = signin.status(found, signin.credentials(row.raw for row in pool.load(auth, found.declared.id)))
        except signin.SignInError as error:
            raise Exit(str(error)) from None
        for line in shown.lines if shown is not None else ():
            print(line)
        return
    if provider in SINGLE_USE:
        pool.load(auth, provider)
    report = _auth_logins.status_of(auth, provider)
    if report.get("free_tier"):
        print(f"{provider}: {pool.FREE_TIER[0]}\n  {pool.FREE_TIER[1]}")
        return
    if not report.get("logged_in"):
        reason = report.get("error")
        print(f"{provider}: logged out" + (f" ({reason})" if reason else ""))
        if provider in pool.EXTERNAL_LOGIN_PROVIDERS and not auth.sources.adopt_external:
            print(pool.ADOPT_NOTICE)
        return
    print(f"{provider}: logged in")
    for key in STATUS_KEYS:
        if value := report.get(key):
            print(f"  {key}: {value}")
    if report.get("grant_expiring"):
        approved = report.get("grant_obtained_at")
        origin = f"device-code grant, approved {approved}" if approved else "reported by Nous Portal"
        print(
            f"  grant expires: {report.get('grant_expires_at')} ({origin}) — "
            f"re-login soon with `hermes auth add {provider} --type oauth`"
        )


def api_key_status(auth: pool.Auth, provider: str) -> dict[str, Any]:
    """Logged in when a usable key is set for the provider or held by its pool."""
    from hermes.model.credentials.singletons import usable_secret

    row = known.auth_row(provider)
    if row is None or (row.auth != "api_key" and provider != "openrouter"):
        return {"logged_in": False}
    keys = ("OPENROUTER_API_KEY",) if provider == "openrouter" else row.keys
    model = auth.config.get("model")
    if isinstance(model, Mapping) and str(model.get("provider") or "").strip().lower() == provider:
        pointer = str(model.get("key_env") or model.get("api_key_env") or "").strip()
        keys = (pointer, *keys) if pointer else keys

    def fits(value: str) -> bool:
        return usable_secret(value) and (provider != "openrouter" or value.strip().startswith("sk-or-"))

    if any(fits(auth.sources.env(k)) for k in keys):
        return {"logged_in": True}
    rows = pool.load(auth, provider)
    first = pool.peek(rows, time.time())
    ordered = ([first] if first else []) + [r for r in rows if r is not first]
    return {"logged_in": any(fits(r.secret.reveal()) for r in ordered)}


# logout ---------------------------------------------------------------------------------------


def config_provider(auth: pool.Auth) -> str | None:
    try:
        user = ConfigStore(auth.home).user()
    except Unreadable:  # an unreadable config selects nothing, as in main
        return None
    model = user.get("model") if isinstance(user, Mapping) else None
    value = model.get("provider") if isinstance(model, Mapping) else None
    return (value.strip().lower() or None) if isinstance(value, str) else None


def _reset_config(auth: pool.Auth) -> None:
    store = ConfigStore(auth.home)
    if not store.config_path.exists():
        return
    model = store.user().get("model")
    if not isinstance(model, Mapping):
        return
    store.set(("model", "provider"), "auto")
    if "base_url" in model:
        store.set(("model", "base_url"), OPENROUTER_URL)


def clear_login(auth: pool.Auth, provider: str) -> bool:
    return auth.store.clear_login(provider)


def logout(auth: pool.Auth, provider: str | None) -> None:
    from hermes.cli.commands.auth import logins as _auth_logins

    if provider and not known.is_known(provider.strip().lower()):
        print(f"Unknown provider: {provider}")
        raise Exit(code=1)
    from_config = config_provider(auth)
    target = (
        provider
        or auth.store.read().active_provider
        or (from_config if from_config in ("nous", "openai-codex", "xai-oauth") else None)
    )
    if not target:
        print("No provider is currently logged in.")
        return
    login = auth.store.read().provider_state("nous") if target == "nous" else None
    if login is not None and login.get("auth_method") == "anonymous":
        print(NOT_SIGNED_IN)
        return
    reset = known.is_known(target.strip().lower()) and from_config == target.strip().lower()
    name = known.display_name(target)
    if not (clear_login(auth, target) or reset):
        print(f"No auth state found for {name}.")
        return
    if target == "nous":
        _auth_logins.forget_shared_nous(auth)
    if reset:
        _reset_config(auth)
    print(f"Logged out of {name}.")
    if not reset:
        print("Model provider configuration was unchanged.")
    elif auth.sources.env("OPENROUTER_API_KEY") or os.environ.get("OPENROUTER_API_KEY"):
        print("Hermes will use OpenRouter for inference.")
    else:
        print("Run `hermes model` or configure an API key to use Hermes.")


def plugin_sign_out(auth: pool.Auth, args: pool.Args, provider: str, *, revoke: bool) -> bool:
    """`hermes auth logout|disconnect` for a plugin provider that words its own sign-out (`main`'s provider
    `auth_handler`): the plugin removes what it keeps, Hermes removes the pool rows it names. False when
    *provider* is no such plugin provider."""
    found = pool.plugin_provider(auth, provider)
    if found is None or found.declared.sign_out is None:
        return False
    account = str(getattr(args, "sub", None) or "").strip()
    try:
        done = signin.sign_out(found, signin.credentials(row.raw for row in pool.load(auth, found.declared.id)),
                               revoke=revoke, account=account)
    except signin.SignInError as error:
        raise Exit(str(error)) from None
    for row_id in done.removed if done is not None else ():
        pool.remove_row(auth, found.declared.id, row_id)
    if done is not None and done.message:
        print(done.message)
    return True


def auth_logout(auth: pool.Auth, args: pool.Args) -> None:
    provider = pool.typed(auth, getattr(args, "provider", None) or "") or None
    if moved := moved_auth_hint("logout", provider or ""):
        raise Exit(moved)
    if provider and plugin_sign_out(auth, args, provider, revoke=False):
        return
    if sub := str(getattr(args, "sub", None) or "").strip():
        raise Exit(
            f"Provider '{provider}' does not support targeted logout with --sub {sub!r}; nothing was changed. "
            f"Use `hermes auth remove {provider} <target>` to remove one credential, or run "
            f"`hermes auth logout {provider}` without --sub to log out entirely."
        )
    logout(auth, provider)


def disconnect(auth: pool.Auth, args: pool.Args) -> None:
    raw = getattr(args, "provider", None)
    provider = pool.typed(auth, raw or "")
    if moved := moved_auth_hint("disconnect", provider):
        raise Exit(moved)
    if provider and plugin_sign_out(auth, args, provider, revoke=True):
        return
    name = provider or raw
    raise Exit(
        f"Provider '{name}' does not support remote account disconnection via `hermes auth disconnect`. "
        f"Use `hermes auth logout {name}` instead."
    )


def upgrade(auth: pool.Auth, args: pool.Args) -> None:
    """`hermes auth upgrade`: sign in with a Nous account (from the free tier, or from nothing), in `main`'s words
    (`hermes_cli/anon_sign_in_cli.py`); nothing is saved before the token is granted. Exit 0 signed in (or already),
    1 not, 130 interrupted."""
    from hermes.cli.commands.auth import app_transfer
    from hermes.cli.commands.auth.logins import console, places
    from hermes.core import units
    from hermes.model.credentials.login import Cancelled, LoginFailed, free_tier, handoff, nous, transport
    from hermes.model.credentials.signin import store_nous

    before = auth.store.read()
    terminal = console(auth)
    if free_tier.signed_in_account(before.provider_state("nous"), units.epoch_seconds(time.time())):
        print(free_tier.ALREADY_SIGNED_IN)
        app_transfer.report(auth, terminal)
        return
    timeout = units.seconds(float(getattr(args, "timeout", None) or 15.0))
    try:
        site = places(auth)
        previous = handoff.guest(before, site)
        done = free_tier.upgrade(terminal, transport(), timeout=timeout, previous=previous,
                                 open_browser=not getattr(args, "no_browser", False) and not terminal.remote)
        now = terminal.now()
        handoff.save(auth.store, site, before, done.state, now,
                     lambda: store_nous(auth.store, auth.sources, done.state, now))
    except (KeyboardInterrupt, Cancelled):
        print(free_tier.CANCELLED)
        raise Exit(code=130) from None
    except nous.CodeExpired:
        print(free_tier.TIMED_OUT)
        raise Exit(code=1) from None
    except (LoginFailed, nous.SignInCopy, OSError, ValueError) as error:
        if isinstance(error, nous.SignInCopy) and error.code == "expired_token":
            print(free_tier.TIMED_OUT)
        else:
            print(f"Sign-in failed: {error}" if str(error) else free_tier.NOT_COMPLETED)
        raise Exit(code=1) from None
    print(f"Signed in as {done.email}." if done.email else "Signed in.")
    app_transfer.report(auth, terminal)


# What `auth remove` cleans beyond the row -----------------------------------------------------


Step = Callable[[pool.Auth, str, PoolRow], None]


def _remove_env(auth: pool.Auth, provider: str, row: PoolRow) -> None:
    name = row.source[4:]
    if not name:
        return
    store = ConfigStore(auth.home)
    in_dotenv = store.env_path.exists() and any(
        line.strip().startswith(f"{name}=") for line in store.env_path.read_text("utf-8-sig", "replace").splitlines()
    )
    in_process = bool(auth.sources.env(name))
    if store.env_path.exists() and store.delete_secret(name):
        print(f"Cleared {name} from .env")
    pool.suppress(auth, provider, row.source)
    if in_process and not in_dotenv:
        print(f"Note: {name} is still set in your shell environment (not in ~/.hermes/.env).")
        print(
            "  Unset it there (shell profile, systemd EnvironmentFile, launchd plist, etc.) or it will keep being "
            "visible to Hermes."
        )
        print(
            f"  The pool entry is now suppressed — Hermes will ignore {name} until you run "
            f"`hermes auth add {provider}`."
        )
    else:
        print(f"Suppressed env:{name} — it will not be re-seeded even if the variable is re-exported later.")


def _clear_login_tokens(auth: pool.Auth, provider: str) -> None:
    if provider in auth.store.read().lent.logins:
        return  # the root's login, borrowed: a profile's removal never clears it (`main` 214291fce7)

    def change(document: dict[str, Any]) -> bool:
        logins = document.get("providers")
        if isinstance(logins, dict) and provider in logins:
            del logins[provider]
            return True
        return False

    if auth.store.transact(change):
        print(f"Cleared {provider} OAuth tokens from auth store")


def _login_store(*hints: str, extra: Callable[[pool.Auth, str], None] | None = None) -> Step:
    def step(auth: pool.Auth, provider: str, row: PoolRow) -> None:
        _clear_login_tokens(auth, provider)
        if extra:
            extra(auth, provider)
        pool.suppress(auth, provider, row.source)
        for hint in hints:
            print(hint)

    return step


def _suppress_only(*hints: str) -> Step:
    def step(auth: pool.Auth, provider: str, row: PoolRow) -> None:
        pool.suppress(auth, provider, row.source)
        for hint in hints:
            print(hint.format(source=row.source))

    return step


def _remove_hermes_pkce(auth: pool.Auth, provider: str, row: PoolRow) -> None:
    path = auth.home / ".anthropic_oauth.json"
    if path.exists():
        try:
            path.unlink()
            print("Cleared Hermes Anthropic OAuth credentials")
        except OSError as error:
            pool.suppress(auth, provider, row.source)
            print(f"Could not delete {path}: {error}")
            return
    pool.suppress(auth, provider, row.source)


def _suppress_codex_device_code(auth: pool.Auth, provider: str) -> None:
    pool.suppress(auth, provider, "device_code")


_CLAUDE_HINTS = (
    "Suppressed claude_code credential — it will not be re-seeded.",
    "Note: Claude Code credentials still live in ~/.claude/.credentials.json",
    "Run `hermes auth add anthropic` to re-enable if needed.",
)
_QWEN_HINTS = (
    "Suppressed qwen-cli credential — it will not be re-seeded.",
    "Note: Qwen CLI credentials still live in ~/.qwen/oauth_creds.json",
    "Run `hermes auth add qwen-oauth` to re-enable if needed.",
)
_CODEX_HINTS = (
    "Suppressed openai-codex device_code source — it will not be re-seeded.",
    "Note: Codex CLI credentials still live in ~/.codex/auth.json",
    "Run `hermes auth add openai-codex` to re-enable if needed.",
)
_CONFIG_HINTS = (
    "Suppressed {source} — it will not be re-seeded.",
    "Note: The underlying value in config.yaml is unchanged.  Edit it directly if you want to remove the "
    "credential from disk.",
)


def removal_step(provider: str, source: str) -> Step | None:
    """The cleanup for a removed row's source; None for a key the user added (nothing outside the row)."""
    if source.startswith("env:"):
        return _remove_env
    steps: dict[tuple[str, str], Step] = {
        ("anthropic", "claude_code"): _suppress_only(*_CLAUDE_HINTS),
        ("anthropic", "hermes_pkce"): _remove_hermes_pkce,
        ("nous", "device_code"): _login_store(),
        ("xai-oauth", "device_code"): _login_store(
            "Run `hermes model` → xAI Grok OAuth (SuperGrok / Premium+) to re-authenticate if needed."
        ),
        ("qwen-oauth", "qwen-cli"): _suppress_only(*_QWEN_HINTS),
        ("minimax-oauth", "oauth"): _login_store(),
    }
    if provider == "openai-codex" and (source == "device_code" or source.endswith(":device_code")):
        return _login_store(*_CODEX_HINTS, extra=_suppress_codex_device_code)
    if source.startswith("config:") or source == "model_config":
        return _suppress_only(*_CONFIG_HINTS)
    return steps.get((provider, source))


# refresh --------------------------------------------------------------------------------------


def refresh(auth: pool.Auth, args: pool.Args) -> None:
    from hermes.cli.commands.auth import logins as _auth_logins

    provider = pool.typed(auth, getattr(args, "provider", ""), listed=True)
    target = getattr(args, "target", None)
    rows = pool.load(auth, provider)
    if not rows:
        raise Exit(f"No {provider} credentials in the pool.")
    if target is None or not str(target).strip():
        if len(rows) != 1:
            raise Exit(
                f"{provider} has {len(rows)} credentials; pass an index, entry id, or exact label "
                f"(see `hermes auth list {provider}`)."
            )
        index, row = 1, rows[0]
    else:
        index, row = pool.target_or_exit(rows, target, provider)
    label = row.raw.get("label") or row.source
    canonical = known.normalize(provider, auth.config)
    refreshable = _auth_logins.REFRESHABLE
    if canonical != provider and canonical in refreshable and row.auth_type == "oauth":
        raise Exit(
            f"{provider} credential #{index} ({label}) is stored under the alias pool {provider!r}, which only "
            f"the {canonical} pool can refresh. Sign in again with `hermes auth add {canonical} --type oauth`."
        )
    if provider not in refreshable or row.auth_type != "oauth" or not row.refresh_token:
        raise Exit(f"{provider} credential #{index} ({label}) is not a refreshable OAuth credential.")
    if provider == "nous" and row.source != "device_code":
        raise Exit(
            f"nous credential #{index} ({label}) is not a refreshable OAuth credential: only the device_code "
            "singleton supports refresh. Reauthenticate with `hermes auth add nous --type oauth`."
        )
    after = _auth_logins.refresh_row(auth, provider, row)
    if after is None:
        state = (
            "it was removed from the pool"
            if not any(r.id == row.id for r in pool.load(auth, provider))
            else "the saved session is no longer valid"
        )
        raise Exit(
            f"Could not renew the {known.display_name(provider)} sign-in for credential #{index} ({label}); "
            f"{state}. Sign in again with `hermes auth add {provider} --type oauth`."
        )
    shown = after.raw.get("label") or after.source
    sys.stdout.write(f"Refreshed {provider} credential #{index} ({shown}); status: ok\n")
