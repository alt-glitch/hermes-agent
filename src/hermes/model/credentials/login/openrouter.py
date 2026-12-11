"""OpenRouter: a PKCE sign-in whose result is an ordinary API key (nothing to refresh).

Locally the browser is redirected to a one-shot server on a port the system picks, under a random
path that stands in for `state` (OpenRouter echoes none). On a remote machine OpenRouter shows the
code on screen and the user pastes it.
"""

from __future__ import annotations

import secrets

from hermes.core.units import Seconds, seconds
from hermes.model.credentials.login._flow import (
    Console,
    LoginFailed,
    Loopback,
    Redirect,
    Unreachable,
    callback_page,
    json_body,
    pkce_challenge,
    pkce_verifier,
    query_url,
    reply_json,
)
from hermes.model.credentials.oauth import NotSent, Post

AUTH_URL = "https://openrouter.ai/auth"
KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
DOCS = "https://openrouter.ai/docs/guides/overview/auth/oauth"
BASE_URL = "https://openrouter.ai/api/v1"


def failed(message: str, code: str, relogin: bool = False) -> LoginFailed:
    return LoginFailed(message, provider="openrouter", code=code, relogin=relogin)


def sign_in(console: Console, post: Post, *, open_browser: bool, timeout: Seconds) -> str:
    verifier = pkce_verifier()
    params = {"code_challenge": pkce_challenge(verifier), "code_challenge_method": "S256"}
    if console.remote:
        url = query_url(AUTH_URL, {**params, "key_label": "hermes-agent"})
        console.say(
            "Remote session detected — using OpenRouter's headless flow.\n"
            f"Open this URL in a browser on any machine, authorize, then paste the code shown:\n  {url}\n"
        )
        code = console.secret("Authorization code: ").strip()
        if not code:
            raise failed("No authorization code entered.", "openrouter_auth_no_code")
    else:
        code = _loopback(console, params, open_browser, timeout)
    console.say("Exchanging the authorization code for an OpenRouter API key...")
    return _exchange(post, code, verifier)


def _loopback(console: Console, params: dict[str, str], open_browser: bool, timeout: Seconds) -> str:
    path = f"/callback/{secrets.token_urlsafe(16)}"
    try:
        server = Loopback("127.0.0.1", 0, path, callback_page("OpenRouter"))
    except OSError as error:
        raise failed(
            f"Could not bind callback server on 127.0.0.1:0: {error}", "openrouter_callback_bind_failed"
        ) from error
    redirect = f"http://127.0.0.1:{server.port}{path}"
    url = query_url(AUTH_URL, {"callback_url": redirect, **params})
    console.say(f"Open this URL to authorize Hermes with OpenRouter:\n  {url}\n\nDocs: {DOCS}")
    if open_browser and console.graphical:
        try:
            opened = console.open_url(url)
        except Exception:
            opened = False
        console.say(
            "Browser opened for OpenRouter authorization."
            if opened
            else "Could not open the browser automatically; use the URL above."
        )
    console.say("Waiting for the OpenRouter callback...")
    console.show(Redirect(url, redirect, timeout))
    result = server.wait(timeout, console.stop)
    if result is None:
        raise failed("Authorization timed out waiting for the local callback.", "openrouter_callback_timeout")
    if result.get("error"):
        raise failed(
            f"OpenRouter authorization failed: {result.get('error_description') or result['error']}",
            "openrouter_auth_denied",
        )
    code = str(result.get("code") or "").strip()
    if not code:
        raise failed("OpenRouter callback did not carry an authorization code.", "openrouter_auth_no_code")
    return code


def _exchange(post: Post, code: str, verifier: str) -> str:
    fields = {"code": code, "code_verifier": verifier, "code_challenge_method": "S256"}
    request = json_body(KEYS_URL, fields, seconds(20.0))
    try:
        reply = post(request)
    except (NotSent, Unreachable, OSError) as error:
        raise failed(f"OpenRouter code exchange failed: {error}", "openrouter_token_exchange_failed") from error
    if reply.status == 403:
        raise failed(
            "OpenRouter rejected the authorization code (invalid, already used, or older than 10 minutes). "
            "Run the login again.",
            "openrouter_token_exchange_denied",
            relogin=True,
        )
    if reply.status >= 400:
        detail = reply.body.decode("utf-8", "replace").strip()[:2048]
        raise failed(
            f"OpenRouter code exchange failed (HTTP {reply.status})." + (f" Response: {detail}" if detail else ""),
            "openrouter_token_exchange_failed",
        )
    payload = reply_json(reply)
    if payload is None:
        raise failed("OpenRouter code exchange returned a non-JSON body.", "openrouter_token_exchange_invalid")
    key = str(payload.get("key") or "").strip() if isinstance(payload, dict) else ""
    if not key:
        raise failed("OpenRouter code exchange response did not include a 'key'.", "openrouter_token_exchange_invalid")
    return key
