"""The provider side of `hermes auth`: run a sign-in and store it as `main` does, say whether a
provider is signed in, renew one row, and word a failed sign-in.

Sign-ins are the flows in `hermes.model.credentials.login`; this module gives them the terminal and
the network, and writes what they return: a self-contained pool row per account (and, where `main`
keeps one, the provider's own login in `providers.<id>`).
"""

from __future__ import annotations

import getpass
import sys
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from hermes.cli.commands import _auth_pool as pool
from hermes.cli.commands._auth_pool import Exit
from hermes.model.credentials.login import Console, LoginFailed, transport
from hermes.model.credentials.oauth import GrantRef, Places, RefreshError, label_from_token, refresh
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
    return Places(auth.home, auth.sources.user_home or auth.home, dict(auth.sources.environ))


def auth_error_text(auth: pool.Auth, error: LoginFailed) -> str:
    """`main`'s wording of a failed sign-in."""
    text = str(error)
    if error.code in ("codex_rate_limited", "model_rate_limited") and not error.relogin:
        return text
    if error.relogin:
        selector = f"-p {auth.home.name} " if auth.home.parent.name == "profiles" else ""
        return f"{text} Run `hermes {selector}model` to re-authenticate."
    if error.provider != "nous" and error.code == "subscription_required":
        return "No active paid subscription found. Please purchase/activate a subscription, then retry."
    if error.provider != "nous" and error.code == "insufficient_credits":
        return "Subscription credits are exhausted. Top up/renew credits, then retry."
    if error.code == "temporarily_unavailable":
        return f"{text} Please retry in a few seconds."
    return text


# Adding a sign-in -----------------------------------------------------------------------------


def _set_login(auth: pool.Auth, provider: str, state: Mapping[str, Any], *, active: bool = True) -> None:
    def change(document: dict[str, Any]) -> None:
        document.setdefault("providers", {})[provider] = dict(state)
        if active:
            document["active_provider"] = provider

    auth.store.transact(change)


def _activate_if_unset(auth: pool.Auth, provider: str) -> None:
    def change(document: dict[str, Any]) -> None:
        if not str(document.get("active_provider") or "").strip():
            document["active_provider"] = provider

    auth.store.transact(change)


def add_login(auth: pool.Auth, args: pool.Args, provider: str, rows: list[PoolRow]) -> PoolRow | None:
    if provider == "nous":
        return _add_nous(auth, args)
    sign_in = _SIGN_INS.get(provider)
    if sign_in is None:
        raise Exit(f"`hermes auth add {provider}` is not implemented for auth type oauth yet.")
    try:
        token, fields = sign_in(auth, args)
    except KeyboardInterrupt:
        print("\nLogin cancelled.")
        raise Exit(code=130) from None
    label = (getattr(args, "label", None) or "").strip() or label_from_token(token, f"{provider}-oauth-{len(rows) + 1}")
    added, size = pool.add_row(auth, provider, {"label": label, "access_token": token, **fields})
    if provider in ("openai-codex", "xai-oauth") and not rows:
        _activate_if_unset(auth, provider)
    print(f'Added {provider} OAuth credential #{size}: "{added.raw.get("label")}"')
    if provider == "openai-codex":
        _same_account(token, rows)
    return added


def _codex(auth: pool.Auth, args: pool.Args) -> tuple[str, dict[str, Any]]:
    from hermes.model.credentials.login import codex

    section = auth.config.get("auth")
    flow = str(section.get("codex_login_flow", "device_code")) if isinstance(section, Mapping) else "device_code"
    creds = codex.sign_in(
        console(auth),
        transport(),
        browser=bool(getattr(args, "browser", False)),
        configured_flow=flow,
        open_browser=not getattr(args, "no_browser", False),
        timeout=getattr(args, "timeout", None),
    )
    source = "manual:loopback_pkce" if creds["source"] == "loopback_pkce" else "manual:device_code"
    return creds["tokens"]["access_token"], {
        "auth_type": "oauth",
        "source": source,
        "refresh_token": creds["tokens"].get("refresh_token"),
        "base_url": creds.get("base_url"),
        "last_refresh": creds.get("last_refresh"),
    }


def _anthropic(auth: pool.Auth, args: pool.Args) -> tuple[str, dict[str, Any]]:
    from hermes.model.credentials.login import anthropic

    creds = anthropic.sign_in(console(auth), transport())
    if not creds:
        raise Exit("Anthropic OAuth login did not return credentials.")
    return creds["access_token"], {
        "auth_type": "oauth",
        "source": "manual:hermes_pkce",
        "refresh_token": creds.get("refresh_token"),
        "expires_at_ms": creds.get("expires_at_ms"),
        "base_url": anthropic.BASE_URL,
    }


def _xai(auth: pool.Auth, args: pool.Args) -> tuple[str, dict[str, Any]]:
    from hermes.model.credentials.login import xai

    creds = xai.sign_in(
        console(auth),
        transport(),
        timeout=getattr(args, "timeout", None) or 20.0,
        open_browser=not getattr(args, "no_browser", False),
        base_url=xai.BASE_URL,
    )
    return creds["tokens"]["access_token"], {
        "auth_type": "oauth",
        "source": "manual:device_code",
        "refresh_token": creds["tokens"].get("refresh_token"),
        "base_url": creds.get("base_url") or xai.BASE_URL,
        "last_refresh": creds.get("last_refresh"),
    }


def _qwen(auth: pool.Auth, args: pool.Args) -> tuple[str, dict[str, Any]]:
    from hermes.model.credentials.login import qwen

    creds = qwen.adopt(auth.sources.user_home or auth.home, auth.sources.environ)
    _set_login(auth, "qwen-oauth", {"base_url": creds["base_url"]} if creds.get("base_url") else {})
    return creds["api_key"], {"auth_type": "oauth", "source": "manual:qwen_cli", "base_url": creds.get("base_url")}


def _minimax(auth: pool.Auth, args: pool.Args) -> tuple[str, dict[str, Any]]:
    from hermes.model.credentials.login import minimax

    login, note = minimax.sign_in(
        console(auth),
        transport(),
        open_browser=not getattr(args, "no_browser", False),
        timeout=getattr(args, "timeout", None) or 15.0,
    )
    _set_login(auth, "minimax-oauth", login)
    print("✓ MiniMax OAuth login successful.")
    if note:
        print(f"Note from MiniMax: {note}")
    return login["access_token"], {
        "auth_type": "oauth",
        "source": "manual:minimax_oauth",
        "refresh_token": login.get("refresh_token"),
        "base_url": login.get("inference_base_url"),
    }


def _openrouter(auth: pool.Auth, args: pool.Args) -> tuple[str, dict[str, Any]]:
    from hermes.model.credentials.login import openrouter

    key = openrouter.sign_in(
        console(auth),
        transport(),
        open_browser=not getattr(args, "no_browser", False),
        timeout=float(getattr(args, "timeout", None) or 300.0),
    )
    return key, {"auth_type": "api_key", "source": "manual:openrouter_pkce", "base_url": openrouter.BASE_URL}


_SIGN_INS = {
    "openai-codex": _codex,
    "anthropic": _anthropic,
    "xai-oauth": _xai,
    "qwen-oauth": _qwen,
    "minimax-oauth": _minimax,
    "openrouter": _openrouter,
}


def _same_account(token: str, earlier: list[PoolRow]) -> None:
    from hermes.model.credentials.oauth import jwt_claims

    def principal(access: str) -> tuple[str, str] | None:
        claims = jwt_claims(access)
        info = claims.get("https://api.openai.com/auth")
        info = info if isinstance(info, Mapping) else {}
        account = str(info.get("chatgpt_account_id") or "").strip()
        member = str(info.get("chatgpt_user_id") or claims.get("sub") or "").strip()
        return (account, member) if account and member else None

    mine = principal(token)
    for position, row in enumerate(earlier, start=1):
        if mine is not None and principal(row.secret) == mine:
            sys.stdout.flush()
            sys.stderr.write(
                f"warning: this login is the same OpenAI account as openai-codex credential #{position} "
                f'("{row.raw.get("label")}"). Both logins share one token family, so OpenAI will revoke the '
                "older one and you gain no extra quota. Log into a different account instead, or keep "
                f"just one (`hermes auth remove openai-codex {position}`).\n"
            )
            return


# Nous -----------------------------------------------------------------------------------------


def _grant_expiring(state: Mapping[str, Any], now: float) -> bool:
    from hermes.model.credentials.store import epoch

    deadline = epoch(state.get("refresh_expires_at"))
    approved = epoch(state.get("grant_obtained_at"))
    deadline = deadline if deadline is not None else (approved + 30 * 86400 if approved is not None else None)
    return deadline is not None and deadline - now <= 3 * 86400


def _add_nous(auth: pool.Auth, args: pool.Args) -> PoolRow | None:
    from hermes.model.credentials.login import nous

    label = (getattr(args, "label", None) or "").strip() or None
    timeout = getattr(args, "timeout", None) or 15.0
    held = auth.store.read().provider_state("nous") or {}
    signed_in = bool(held.get("access_token")) and held.get("auth_method") != "anonymous"
    shared = nous.read_shared(places(auth))
    if (
        not signed_in
        and shared
        and shared.get("auth_method") != "anonymous"
        and not _grant_expiring(shared, time.time())
    ):
        state = _offer_shared(auth, shared, timeout)
        if state is not None:
            return _save_nous(auth, state, label, "Imported")
    insecure = bool(getattr(args, "insecure", False))
    ca_bundle = getattr(args, "ca_bundle", None)
    verify: bool | str = False if insecure else (ca_bundle or True)
    try:
        state = nous.sign_in(
            console(auth),
            transport(verify),
            portal_url=getattr(args, "portal_url", None),
            inference=getattr(args, "inference_url", None),
            client_id=getattr(args, "client_id", None),
            scope=getattr(args, "scope", None),
            open_browser=not getattr(args, "no_browser", False),
            timeout=timeout,
            insecure=insecure,
            ca_bundle=ca_bundle,
        )
    except LoginFailed:
        raise
    except (nous.SignInCopy, OSError, ValueError) as error:
        raise Exit("\n".join(_failure_lines(error, "hermes auth add nous"))) from error
    return _save_nous(auth, state, label, "Saved")


def _offer_shared(auth: pool.Auth, shared: Mapping[str, Any], timeout: float) -> dict[str, Any] | None:
    from hermes.cli.commands._auth_add import ask
    from hermes.model.credentials.login import nous

    print()
    print(f"Found existing Nous OAuth credentials at {nous.shared_path(places(auth))}")
    answer = ask("Import these credentials? [Y/n]: ")
    if answer is not None and answer.lower() not in ("", "y", "yes"):
        return None
    print("Rehydrating Nous session from shared credentials...")
    try:
        state = {**shared, "tls": {"insecure": False, "ca_bundle": None}}
        return nous.settle({**state, "access_token": ""}, transport(), timeout, time.time())
    except (LoginFailed, OSError, ValueError) as error:
        if isinstance(error, LoginFailed) and error.relogin:
            nous.forget_shared(places(auth))
        print("Could not refresh shared credentials — falling back to device-code login.")
        return None


def _save_nous(auth: pool.Auth, state: Mapping[str, Any], label: str | None, verb: str) -> PoolRow | None:
    from hermes.model.credentials.login import nous

    saved = {**state, **({"label": label} if label else {})}
    _set_login(auth, "nous", saved)
    nous.write_shared(saved, places(auth), time.time())
    row = next((r for r in pool.load(auth, "nous") if r.source == "device_code"), None)
    shown = row.raw.get("label") if row else label_from_token(str(state.get("access_token") or ""), "nous-oauth-1")
    print(f'{verb} nous OAuth {"device-code " if verb == "Saved" else ""}credentials: "{shown}"')
    return row


def _failure_lines(error: BaseException, retry: str) -> list[str]:
    from hermes.model.credentials.login import nous
    from hermes.model.credentials.oauth import NotSent

    if isinstance(error, nous.SignInCopy):
        return str(error).splitlines()
    network = (
        isinstance(error, NotSent | ConnectionError)
        or (isinstance(error, TimeoutError) and not isinstance(error, nous.CodeExpired))
        or type(error).__name__ == "Unreachable"
    )
    lead = (
        f"Could not sign in: Hermes could not reach portal.nousresearch.com. Check your internet connection or "
        f"proxy, then run `{retry}` again."
        if network
        else f"Could not sign in. Run `{retry}` to try again, or `hermes model` to pick a different provider."
    )
    return [lead, f"  Details: {str(error).strip() or type(error).__name__}"]


def forget_shared_nous(auth: pool.Auth) -> None:
    from hermes.model.credentials.login import nous

    nous.forget_shared(places(auth))


# Status ---------------------------------------------------------------------------------------


def status_of(auth: pool.Auth, provider: str) -> dict[str, Any]:
    from hermes.cli.commands._auth_status import api_key_status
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
    now = time.time()
    access = str(state.get("access_token") or "")
    if not access:
        return {"logged_in": False, "error": "No access token found for Nous Portal login."}
    if nous.invoke_problem(access, state, now) is not None:
        try:
            refresh(auth.store, GrantRef("nous"), transport(), places=places(auth))
        except RefreshError as error:
            return {"logged_in": False, "error": str(error)}
        state = auth.store.read().provider_state("nous") or state
    report: dict[str, Any] = {"logged_in": True}
    if _grant_expiring(state, now):
        from hermes.model.credentials.store import epoch

        deadline = epoch(state.get("refresh_expires_at"))
        approved = state.get("grant_obtained_at")
        approved_at = epoch(approved)
        if deadline is None and approved_at is not None:
            deadline = approved_at + 30 * 86400
        report.update(
            grant_expiring=True,
            grant_obtained_at=approved if not state.get("refresh_expires_at") else None,
            grant_expires_at=nous.iso(deadline) if deadline else None,
        )
    return report


def _pool_login(auth: pool.Auth, provider: str) -> bool:
    from hermes.model.credentials.oauth import jwt_expiry

    first = pool.peek(pool.load(auth, provider), time.time())
    if first is None or not first.secret:
        return False
    exp = jwt_expiry(first.secret)
    return exp is None or exp > time.time()


def _codex_status(auth: pool.Auth) -> dict[str, Any]:
    if _pool_login(auth, "openai-codex"):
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
