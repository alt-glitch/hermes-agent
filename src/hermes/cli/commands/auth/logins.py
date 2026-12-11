"""The provider side of `hermes auth`: run a sign-in and store it as `main` does, say whether a
provider is signed in, renew one row, and word a failed sign-in.

Sign-ins are the flows in `hermes.model.credentials.login`; this module gives them the terminal and
the network, and writes what they return: a self-contained pool row per account (and, where `main`
keeps one, the provider's own login in `providers.<id>`).
"""

import getpass
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.cli.commands.auth import pool as pool
from hermes.cli.commands.auth.pool import Exit
from hermes.cli.table.auth import AuthAdd
from hermes.core import units
from hermes.core.config.views import ModelSection
from hermes.model.credentials import providers as known
from hermes.model.credentials.login import Cancelled, Console, LoginFailed, transport
from hermes.model.credentials.oauth import GrantRef, Places, RefreshError, refresh
from hermes.model.credentials.signin import SignInOptions, Tls, grant_expiring
from hermes.model.credentials.specs import SPECS
from hermes.model.credentials.store import PoolRow, RowStatus

if TYPE_CHECKING:
    pass

REFRESHABLE = frozenset({"anthropic", "nous", "openai-codex", "xai-oauth"})


def console(auth: pool.Auth) -> Console:
    def say(line: str) -> None:
        print(line, flush=True)

    return Console(say=say, ask=input, secret=getpass.getpass, environ=dict(auth.sources.environ))


def places(auth: pool.Auth) -> Places:
    return Places(auth.home, auth.sources.user_home or auth.home, dict(auth.sources.environ), auth.sources.keychain)


def auth_error_text(auth: pool.Auth, error: LoginFailed) -> str:
    """`main`'s wording of a failed sign-in (without the "Login failed: " lead)."""
    from hermes.model.credentials.signin import failure_of

    words = failure_of(error, error.provider, auth.home.name, in_profile=auth.home.parent.name == "profiles")
    return words.message.removeprefix("Login failed: ")


def options(args: AuthAdd) -> SignInOptions:
    return SignInOptions(
        label=(args.label or "").strip(),
        open_browser=not args.no_browser,
        browser=args.browser,
        timeout=None if args.timeout is None else units.seconds(args.timeout),
        portal_url=args.portal_url or "",
        inference_url=args.inference_url or "",
        client_id=args.client_id or "",
        scope=args.scope or "",
        tls=Tls(insecure=args.insecure, ca_bundle=args.ca_bundle or ""),
    )


def add_login(auth: pool.Auth, args: AuthAdd, provider: str, rows: list[PoolRow]) -> PoolRow | None:
    """Run the provider's sign-in on this terminal and store it (`hermes.model.credentials.signin`)."""
    from hermes.model.credentials import signin
    from hermes.model.credentials.login import nous

    if provider not in signin.providers():
        raise Exit(f"`hermes auth add {provider}` is not implemented for auth type oauth yet.")
    try:
        done = signin.sign_in(provider, auth.store, auth.sources, console(auth), options(args))
    except (KeyboardInterrupt, Cancelled):
        print("\nLogin cancelled.")
        raise Exit(code=130) from None
    except LoginFailed:
        raise
    except (signin.NotSaved, signin.Unfinished) as error:
        raise Exit(str(error)) from error
    except (OSError, ValueError, nous.SignInCopy) as error:
        if provider != "nous":
            raise
        raise Exit(signin.failure_of(error, provider).message) from error
    if provider == "nous" and done.row_id is None:
        return None
    return next((r for r in auth.store.read().rows(provider) if r.id == done.row_id), None)


def forget_shared_nous(auth: pool.Auth) -> None:
    from hermes.model.credentials.login import nous

    nous.forget_shared(places(auth))


# Status ---------------------------------------------------------------------------------------


def status_of(auth: pool.Auth, provider: str) -> dict[str, Any]:
    from hermes.model.credentials.providers import auth_row

    readers = {
        "nous": _nous_status,
        "openai-codex": _codex_status,
        "xai-oauth": _xai_status,
        "qwen-oauth": _qwen_status,
        "minimax-oauth": _minimax_status,
    }
    if provider in readers:
        return readers[provider](auth)
    row = auth_row(provider)
    if provider == "openrouter" or (row is not None and row.auth == "api_key"):
        return api_key_status(auth, provider)
    return {"logged_in": False}


def _nous_status(auth: pool.Auth) -> dict[str, Any]:
    from hermes.model.credentials.login import nous

    state = auth.store.read().provider_state("nous")
    if state is None:
        return {"logged_in": False}
    if state.get("auth_method") == "anonymous":
        return {"logged_in": False, "free_tier": state.get("welcome_claim") is True}
    now = units.epoch_seconds(time.time())
    access = str(state.get("access_token") or "")
    if not access:
        return {"logged_in": False, "error": "No access token found for Nous Portal login."}
    if (problem := nous.invoke_problem(access, state, now)) is not None:
        if not str(state.get("refresh_token") or "").strip():
            return {"logged_in": False, "error": str(nous.unusable(problem, no_refresh=True))}
        try:
            refresh(auth.store, GrantRef("nous"), transport(), places=places(auth))
        except RefreshError as error:
            return {"logged_in": False, "error": str(error)}
        state = auth.store.read().provider_state("nous") or state
    report: dict[str, Any] = {"logged_in": True}
    if grant_expiring(state, now):
        from hermes.model.credentials.store import epoch

        deadline = epoch(state.get("refresh_expires_at"))
        approved = state.get("grant_obtained_at")
        approved_at = epoch(approved)
        if deadline is None and approved_at is not None:
            deadline = approved_at + 30 * 86400
        report.update(
            grant_expiring=True,
            grant_obtained_at=approved if not state.get("refresh_expires_at") else None,
            grant_expires_at=nous.iso(units.epoch_seconds(deadline)) if deadline else None,
        )
    return report


def _pool_login(auth: pool.Auth, provider: str) -> bool:
    from hermes.model.credentials.oauth import jwt_expiry

    first = pool.peek(pool.load(auth, provider), time.time())
    if first is None or not first.secret:
        return False
    exp = jwt_expiry(first.secret.reveal())
    return exp is None or exp > time.time()


def _codex_status(auth: pool.Auth) -> dict[str, Any]:
    if _pool_login(auth, "openai-codex"):
        return {"logged_in": True}
    # `main`'s read-only status takes any pooled login that still holds a token, expired or not: the
    # next turn refreshes it (`resolve_codex_runtime_credentials(read_only=True)`, `_pool_fallback`).
    benched = (RowStatus.DEAD, RowStatus.EXHAUSTED)
    if any(r.secret and r.status not in benched for r in pool.load(auth, "openai-codex")):
        return {"logged_in": True}
    relogin = "hermes auth add openai-codex --type oauth"
    tokens = (auth.store.read().provider_state("openai-codex") or {}).get("tokens")
    if not isinstance(tokens, Mapping):
        return {"logged_in": False, "error": f"No Codex credentials stored. Run `{relogin}` to authenticate."}
    if not str(tokens.get("access_token") or "").strip():
        return {"logged_in": False, "error": f"Codex auth is missing access_token. Run `{relogin}` to re-authenticate."}
    if not str(tokens.get("refresh_token") or "").strip():
        return {
            "logged_in": False,
            "error": f"Codex auth is missing refresh_token. Run `{relogin}` to re-authenticate.",
        }
    return {"logged_in": True}


def _xai_status(auth: pool.Auth) -> dict[str, Any]:
    if _pool_login(auth, "xai-oauth"):
        return {"logged_in": True}
    tokens = (auth.store.read().provider_state("xai-oauth") or {}).get("tokens")
    if isinstance(tokens, Mapping) and str(tokens.get("access_token") or "").strip():
        return {"logged_in": True}
    return {
        "logged_in": False,
        "error": "No xAI OAuth credentials stored. Select xAI Grok OAuth (SuperGrok / Premium+) in `hermes model`.",
    }


def _qwen_status(auth: pool.Auth) -> dict[str, Any]:
    from hermes.model.credentials.login import qwen

    try:
        creds = qwen.adopt(auth.sources.user_home or auth.home, auth.sources.environ)
    except LoginFailed as error:
        return {"logged_in": False, "error": str(error)}
    expiry = creds.get("expires_at_ms")
    if not isinstance(expiry, int) or (time.time() + 120) * 1000 >= expiry:
        row = next((r for r in pool.load(auth, "qwen-oauth") if r.source == "qwen-cli"), None)
        if row is None:
            return {"logged_in": False, "error": "Qwen OAuth refresh failed."}
        try:
            refresh(auth.store, GrantRef("qwen-oauth", row.id), transport(), force=True, places=places(auth))
        except RefreshError as error:
            return {"logged_in": False, "error": str(error)}
    return {"logged_in": True}


def _minimax_status(auth: pool.Auth) -> dict[str, Any]:
    from hermes.model.credentials.store import epoch

    state = auth.store.read().provider_state("minimax-oauth")
    if not state or not state.get("access_token"):
        return {"logged_in": False}
    until = epoch(state.get("expires_at"))
    return {"logged_in": until is None or until > time.time(), "expires_at": state.get("expires_at")}


# Renewing one row -----------------------------------------------------------------------------


def refresh_row(auth: pool.Auth, provider: str, row: PoolRow) -> PoolRow | None:
    """Force a refresh of *row*'s grant and clear its bench; None when the grant cannot be renewed."""
    spec = SPECS.get(provider)
    if spec is None:
        return None
    ref = GrantRef(provider, None if row.source == spec.mirror else row.id)
    try:
        refresh(auth.store, ref, transport(), force=True, places=places(auth))
    except RefreshError:
        return None

    def healthy(document: dict[str, Any]) -> None:
        from hermes.model.credentials.store import pool_rows

        for held in pool_rows(document, provider):
            if isinstance(held, dict) and held.get("id") == row.id:
                held.update(
                    dict.fromkeys(
                        (
                            "last_status_at",
                            "last_error_code",
                            "last_error_reason",
                            "last_error_message",
                            "last_error_reset_at",
                        )
                    ),
                    last_status="ok",
                )

    auth.store.transact(healthy)
    after = next((r for r in auth.store.read().rows(provider) if r.id == row.id), None)
    return after if after is not None and after.status is not RowStatus.DEAD else None


def api_key_status(auth: pool.Auth, provider: str) -> dict[str, Any]:
    """Logged in when a usable key is set for the provider or held by its pool."""
    from hermes.model.credentials.singletons import usable_secret

    row = known.auth_row(provider)
    if row is None or (row.auth != "api_key" and provider != "openrouter"):
        return {"logged_in": False}
    keys = ("OPENROUTER_API_KEY",) if provider == "openrouter" else row.keys
    model = ModelSection.of(auth.config)
    if model.provider.strip().lower() == provider:
        legacy = model.unknown.get("api_key_env")  # main's earlier spelling of key_env, still read
        pointer = (model.key_env or (legacy if isinstance(legacy, str) else "")).strip()
        keys = (pointer, *keys) if pointer else keys

    def fits(value: str) -> bool:
        return usable_secret(value) and (provider != "openrouter" or value.strip().startswith("sk-or-"))

    if any(fits(auth.sources.env(k)) for k in keys):
        return {"logged_in": True}
    rows = pool.load(auth, provider)
    first = pool.peek(rows, time.time())
    ordered = ([first] if first else []) + [r for r in rows if r is not first]
    return {"logged_in": any(fits(r.secret.reveal()) for r in ordered)}
