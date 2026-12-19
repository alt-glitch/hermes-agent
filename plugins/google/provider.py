"""The Google AI Ultra plan as a plugin model provider (plugin API 1.6): the entry points the manifest names.

main registered a `ProviderProfile` (account.py) whose hooks Hermes' core called: `auth_handler` for `hermes auth
add|status|logout|disconnect`, `refresh_credential`, `create_client` for inference. Here each is one function of
`hermes_plugin.provider`'s protocol, and the code behind them is main's (account_auth, account_store, dpop,
account_client, interactions, error_policy), unchanged where it could be.

- `sign_in(ui)`: Google Desktop OAuth with PKCE, an OIDC nonce and an ES256 DPoP key, the browser coming back to a
  loopback listener (`ui.redirect`, main's plugin PKCE login with its paste fallback over SSH); tokens and the key
  go to the account store (`<profile>/credentials/google_accounts.json` or the OS keychain), the credential
  Hermes keeps is the access token with main's pool fields.
- `refresh(credential, plugin)`: the DPoP-bound refresh of that account (single-use rotating refresh token).
- `stream(call)`: one stateless `interactions:createPerUserQuota` request; main's OpenAI-shaped chunks as dicts.
- `status` / `sign_out`: main's `hermes auth status|logout|disconnect` words for this provider.

Gemini's thought signatures ride in the transcript as `reasoning_details` entries of type `google_signature`
(Hermes keeps those and hands them back; it does not keep a tool call's `extra_content`), and are put back where
main's wire code reads them before the next request.
"""

import base64
import contextlib
import hashlib
import hmac
import secrets
import time
from collections.abc import Iterator, Mapping, Sequence
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlencode

import httpx
from hermes_plugin import Plugin
from hermes_plugin.provider import (
    REASONS,
    Credential,
    ProviderCall,
    ProviderError,
    ProviderStatus,
    SignedOut,
    SignIn,
)

from . import env
from .account import FALLBACK_MODELS, _thinking_config, current_model_id
from .account_auth import (
    DEFAULT_GOOGLE_DESKTOP_CLIENT_ID,
    GOOGLE_AUTHORIZE_URL,
    GOOGLE_OAUTH_SCOPES,
    GOOGLE_REDIRECT_PATH,
    GOOGLE_TOKEN_URL,
    _format_grant_remaining,
    _is_grant_expired,
    _is_inheriting_from_root,
    _resolve_desktop_client_credentials,
    disconnect_google_account,
    exchange_authorization_code,
    refresh_access_token,
    sign_out_local,
)
from .account_client import GoogleAccountClient
from .account_store import GoogleAccountStore
from .errors import AuthError
from .from_core import bare_gemini_model_id
from .native_adapter import GeminiAPIError

PROVIDER = "google-ai-ultra"
LABEL = "Google AI Ultra plan"
POOL_SOURCE = "manual:loopback_pkce"   # main's `auth_oauth_pkce_plugin.POOL_SOURCE`
SIGN_IN_TIMEOUT = 600.0                # main's DEFAULT_OAUTH_TIMEOUT_SECONDS
SIGNATURE = "google_signature"         # the reasoning_details entry carrying a Gemini thought signature
USER_AGENT = "hermes-agent (google plugin)"


@contextlib.contextmanager
def _variables(plugin: Plugin) -> Iterator[None]:
    """The profile's Google variables for main's code (`env.get_secret`) while one entry point runs."""
    token = env.VARIABLES.set({name: plugin.secret(name) or "" for name in env.NAMES})
    try:
        yield
    finally:
        env.VARIABLES.reset(token)


def _store(plugin: Plugin) -> GoogleAccountStore:
    return GoogleAccountStore.of_profile(plugin.home, plugin.root_home)


# Sign-in -----------------------------------------------------------------------------------------------------


def _pkce() -> tuple[str, str]:
    """An RFC 7636 S256 verifier and its challenge."""
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(challenge).rstrip(b"=").decode("ascii")


def sign_in(ui: SignIn) -> Credential:
    """`hermes auth add google-ai-ultra` (main's `google_auth_handler("add")` over `auth_oauth_pkce_plugin.login`)."""
    plugin = ui.plugin
    with _variables(plugin):
        store = _store(plugin)
        try:
            client_id, client_secret, _ = _resolve_desktop_client_credentials(None, None, token_url=GOOGLE_TOKEN_URL)
        except AuthError as error:
            raise SystemExit(str(error)) from None
        verifier, challenge = _pkce()
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        redirects: list[str] = []

        def authorize(redirect_uri: str) -> str:
            redirects.append(redirect_uri)
            # main's `_authorize_url` (auth_oauth_pkce_plugin): these parameters, in this order.
            return GOOGLE_AUTHORIZE_URL + "?" + urlencode({
                "client_id": client_id, "response_type": "code", "redirect_uri": redirect_uri, "state": state,
                "code_challenge": challenge, "code_challenge_method": "S256", "nonce": nonce,
                "scope": " ".join(GOOGLE_OAUTH_SCOPES)})

        try:
            answer = ui.redirect(authorize, callback=GOOGLE_REDIRECT_PATH, timeout=SIGN_IN_TIMEOUT, label=LABEL)
        except TimeoutError:
            raise SystemExit("google: Timed out waiting for the Google sign-in to finish in the browser.") from None
        except ValueError as error:
            raise SystemExit(f"google: {error}") from None
        if not hmac.compare_digest(str(answer.get("state") or "").encode(), state.encode()):
            raise SystemExit("google: callback state mismatch — the redirect did not come from this login. Aborting.")
        if answer.get("error") == "access_denied":
            raise SystemExit(f"{LABEL} sign-in was canceled. Existing accounts were kept unchanged. "
                             f"Run `hermes auth add {PROVIDER}` whenever you want to try again.")
        if answer.get("error"):
            raise SystemExit(f"google: authorization failed: {answer.get('error_description') or answer['error']}")
        code = str(answer.get("code") or "").strip()
        if not code:
            raise SystemExit("google: callback carried no authorization code.")
        try:
            done = exchange_authorization_code(code=code, code_verifier=verifier, redirect_uri=redirects[-1],
                                               client_id=client_id, client_secret=client_secret,
                                               expected_nonce=nonce, store=store)
        except AuthError as error:
            raise SystemExit(str(error)) from None
    ui.show(f"Signed in to {LABEL}" + (f" ({done['email']})" if done.get("email") else "") + ".")
    return Credential(kind="oauth", secret=done["access_token"], label=done.get("email") or LABEL,
                      expires_at=float(done["expires_at"]) if done.get("expires_at") else None,
                      extra=_pool_fields(done, client_id))


def _pool_fields(done: Mapping[str, Any], client_id: str) -> dict[str, Any]:
    """The pool row's own fields main's `_persist_google_pool_entry` wrote beside the token."""
    return {"refresh_token": done.get("pool_refresh_token"), "google_sub": done.get("sub") or "",
            "email": done.get("email") or "", "client_id": done.get("client_id") or client_id,
            "granted_scopes": list(done.get("granted_scopes") or GOOGLE_OAUTH_SCOPES),
            "storage_backend": done.get("storage_backend") or "file", "source": POOL_SOURCE}


def refresh(credential: Credential, plugin: Plugin) -> Credential:
    """main's `google_refresh_credential`: the account's DPoP-bound refresh, adopting a token another process or
    profile already refreshed."""
    with _variables(plugin):
        extra = dict(credential.extra)
        try:
            done = refresh_access_token(sub=str(extra.get("google_sub") or "") or None,
                                        refresh_token=str(extra.get("refresh_token") or "") or None,
                                        caller_access_token=credential.secret, store=_store(plugin),
                                        adopt_fresh=True)
        except AuthError as error:
            raise ProviderError(str(error), reason="auth_permanent" if error.relogin_required else "auth",
                                retryable=bool(error.retryable)) from None
    extra["refresh_token"] = done.get("pool_refresh_token")
    return Credential(kind=credential.kind, secret=done["access_token"], label=credential.label,
                      expires_at=float(done["expires_at"]) if done.get("expires_at") else None, extra=extra,
                      id=credential.id)


# Status and sign-out -----------------------------------------------------------------------------------------


def status(credentials: Sequence[Credential], plugin: Plugin) -> ProviderStatus:
    """main's `google_auth_handler("status")` words."""
    store = _store(plugin)
    effective, inherited = store.resolve_effective_store()
    accounts = effective.list_accounts()
    active_sub = effective.active_sub()
    now = time.time()
    if not accounts:
        # main told a dead pool row (an expired 7-day grant: the store dropped the account) from a pre-DPoP pilot row
        # (no Google subject); Hermes keeps a row's status to itself, so a row with a subject reads as the former.
        signed = next((c for c in credentials if c.extra.get("google_sub")), None)
        if signed is not None:
            who = str(signed.extra.get("email") or signed.label or "").strip() or "your account"
            line = (f"{PROVIDER}: session expired for {who} (Google sign-in grants expire after 7 days). "
                    f"Run `hermes auth add {PROVIDER}` to sign in again.")
        elif credentials:
            line = (f"{PROVIDER}: legacy pilot session detected (missing device DPoP key). "
                    f"Run `hermes auth add {PROVIDER}` to sign in again with your Google AI Ultra plan.")
        else:
            line = f"{PROVIDER}: logged out"
        return ProviderStatus(logged_in=False, lines=(line,))
    origin = ", inherited from default profile" if inherited else ""
    expired_all = all(_is_grant_expired(account, now=now) for account in accounts)
    lines = [f"{PROVIDER}: session expired (Google sign-in grants expire after 7 days{origin}). "
             f"Run `hermes auth add {PROVIDER}` to sign in again." if expired_all else
             f"{PROVIDER}: signed in (Google AI Ultra plan{origin})"]
    for account in accounts:
        expired = _is_grant_expired(account, now=now)
        remaining = _format_grant_remaining(account, now=now)
        timing = f", {remaining}" if remaining else ""
        marker = " [expired]" if expired else (" [active]" if account.sub == active_sub else "")
        lines.append(f"  - {account.email or account.sub} (sub: {account.sub}, storage: {account.storage_backend}"
                     f"{timing}){marker}")
    active = next((a for a in accounts if a.sub == active_sub), accounts[0])
    return ProviderStatus(logged_in=not expired_all, label=active.email or LABEL, lines=tuple(lines))


INHERITED = ("No local Google AI Ultra sign-in in this profile; the active sign-in is inherited from the default "
             "profile. Switch to the default profile to sign out or disconnect it.")


def sign_out(credentials: Sequence[Credential], plugin: Plugin, *, revoke: bool, account: str) -> SignedOut:
    """main's `hermes auth logout|disconnect google-ai-ultra [--sub]`: local tokens and the DPoP key go (and with
    *revoke* the grant at Google, even offline locally); the pool rows of the removed accounts go too."""
    store = _store(plugin)
    if _is_inheriting_from_root(store):
        return SignedOut(message=INHERITED)
    sub = account or None
    outcome = (disconnect_google_account(sub, store=store) if revoke else sign_out_local(sub, store=store))
    gone = set(outcome["removed_subs"])
    removed = tuple(c.id for c in credentials if sub is None or str(c.extra.get("google_sub") or "") in gone)
    count = len(outcome["removed_subs"])
    if not revoke:
        message = (f"Signed out on this device ({count} account(s) removed). "
                   "Your Google Account connection on other devices was preserved.")
    elif outcome["revoked"]:
        message = (f"Disconnected Google Account ({count} account(s) revoked and removed). "
                   f"Manage connected apps at {outcome['connections_url']}")
    else:
        detail = f" ({outcome['revoke_error']})" if outcome["revoke_error"] else ""
        message = (f"Local credentials removed ({count} account(s)), but remote revocation could not be "
                   f"confirmed{detail}. To finish revoking access, visit {outcome['connections_url']}")
    return SignedOut(removed=removed, message=message)


# Inference ---------------------------------------------------------------------------------------------------


def _with_signatures(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The transcript with each Gemini thought signature back in `extra_content`, where main's wire reads it."""
    out = []
    for message in messages:
        row = dict(message)
        details = [d for d in row.get("reasoning_details") or () if isinstance(d, Mapping)]
        marks = [d for d in details if d.get("type") == SIGNATURE]
        if marks:
            calls = [dict(c) for c in row.get("tool_calls") or ()]
            for mark in marks:
                extra = mark.get("extra_content")
                if mark.get("call_id"):
                    for call in calls:
                        if call.get("id") == mark["call_id"]:
                            call["extra_content"] = extra
                else:
                    row["extra_content"] = extra
            if calls:
                row["tool_calls"] = calls
            rest = [d for d in details if d.get("type") != SIGNATURE]
            if rest:
                row["reasoning_details"] = rest
            else:
                row.pop("reasoning_details", None)
        out.append(row)
    return out


def _plain(value: Any) -> Any:
    """A chunk main's wire built (SimpleNamespace) as the plain JSON value Hermes folds; None fields dropped."""
    if isinstance(value, SimpleNamespace):
        return {k: _plain(v) for k, v in vars(value).items() if v is not None}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _chunk(chunk: Any) -> dict[str, Any]:
    """One chunk for Hermes: thought signatures move from `extra_content` into `reasoning_details`."""
    out = _plain(chunk)
    for choice in out.get("choices") or ():
        delta = choice.get("delta") or {}
        marks = []
        if isinstance(extra := delta.pop("extra_content", None), dict):
            marks.append({"type": SIGNATURE, "extra_content": extra})
        for call in delta.get("tool_calls") or ():
            if isinstance(extra := call.pop("extra_content", None), dict):
                marks.append({"type": SIGNATURE, "call_id": call.get("id") or "", "extra_content": extra})
        if marks:
            delta["reasoning_details"] = [*delta.get("reasoning_details", ()), *marks]
    return out


_REASONS = {401: "auth", 403: "auth_permanent", 402: "billing", 404: "model_not_found", 429: "rate_limit",
            500: "server_error", 502: "server_error", 503: "overloaded", 504: "timeout"}


def _failure(error: GeminiAPIError) -> ProviderError:
    """main's classified Google error in Hermes' recovery words: the policy's own failover reason, retry and
    fallback verdict (error_policy `error_from_decision`); an unclassified HTTP error by its status, a 400 that
    rejects the key as auth (main's error_classifier.py:1594: `API_KEY_INVALID` or its words). The error's own
    one-liner (status, Google's words, the fix) is what the user reads, as main's api_error_summary.py:211."""
    details = error.details if isinstance(error.details, dict) else {}
    reason = str(details.get("failover_reason") or "") if details.get("kind") else ""
    if reason not in REASONS:
        reason = _REASONS.get(error.status_code or 0, "format_error" if error.status_code == 400 else "unknown")
        if error.status_code == 400 and _rejects_the_key(error, details):
            reason = "auth"
    if not details.get("kind"):
        return ProviderError(str(error), reason=reason, status=error.status_code, retry_after=error.retry_after,
                             as_is=True)
    return ProviderError(str(error), reason=reason, retryable=bool(details.get("retryable")),
                         fallback=bool(details.get("should_fallback")), status=error.status_code,
                         retry_after=error.retry_after, as_is=True)


_KEY_REJECTED = ("api key not valid", "api_key_invalid")


def _rejects_the_key(error: GeminiAPIError, details: dict[str, Any]) -> bool:
    """main's 400-as-auth rule for Google: the ErrorInfo reason `API_KEY_INVALID` (the words can be a bare "Bad
    Request", #150942) or the words of one."""
    words = f"{error} {details.get('message') or ''}".lower()
    return details.get("reason") == "API_KEY_INVALID" or any(phrase in words for phrase in _KEY_REJECTED)


def stream(call: ProviderCall) -> Iterator[dict[str, Any]]:
    """One model request on the Google AI Ultra plan (main's `GoogleAccountClient`, streaming)."""
    if call.credential is None or not call.credential.secret:
        raise ProviderError(GoogleAccountClient.MISSING_KEY_ERROR, reason="auth", fallback=True)
    model = current_model_id(call.model) or bare_gemini_model_id(call.model) or FALLBACK_MODELS[0]
    reasoning = None if call.reasoning is None else {"enabled": call.reasoning.enabled,
                                                    "effort": call.reasoning.effort}
    thinking = _thinking_config(model, reasoning)
    timeout = httpx.Timeout(connect=15.0, read=call.timeout, write=30.0, pool=30.0)
    with httpx.Client(timeout=timeout, follow_redirects=False) as http:
        client = GoogleAccountClient(api_key=call.credential.secret, http=http, timeout=timeout,
                                     user_agent=USER_AGENT)
        try:
            for chunk in client.create(model=model, messages=_with_signatures(call.messages),
                                       tools=list(call.tools) or None, max_tokens=call.max_tokens,
                                       response_format=call.response_format, stream=True,
                                       extra_body={"thinking_config": thinking} if thinking else {}):
                if call.cancelled():
                    return
                yield _chunk(chunk)
        except GeminiAPIError as error:
            raise _failure(error) from None


__all__ = ["DEFAULT_GOOGLE_DESKTOP_CLIENT_ID", "refresh", "sign_in", "sign_out", "status", "stream"]
