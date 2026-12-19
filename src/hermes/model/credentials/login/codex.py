"""OpenAI Codex (ChatGPT sign-in): the device-code login, the browser login on localhost:1455, and refresh.

The device login asks auth.openai.com for a user code, waits while the user enters it, then trades
the authorization code it is handed for a token pair. The browser login is an authorization-code
grant with PKCE whose redirect lands on port 1455 (the only port OpenAI redirects to); when that port
is taken it falls back to the device login. Either way Hermes holds its own session, apart from the
Codex CLI's.
"""

import base64
import binascii
import hmac
import json
import secrets
from collections.abc import Mapping
from typing import Any

from hermes.core.units import Seconds, seconds
from hermes.model.credentials.login.flow import (
    Console,
    DeviceCode,
    LoginFailed,
    Loopback,
    Redirect,
    Unreachable,
    callback_page,
    form,
    json_body,
    pkce_challenge,
    pkce_verifier,
    query_url,
    reply_json,
    retry_after,
)
from hermes.model.credentials.oauth import (
    NotSent,
    Post,
    RefreshSpec,
    Refused,
    TokenReply,
    TokenRequest,
    Tokens,
    oauth_error,
    z_time,
)

ISSUER = "https://auth.openai.com"
CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"
TOKEN_URL = f"{ISSUER}/oauth/token"
BASE_URL = "https://chatgpt.com/backend-api/codex"
PORT, CALLBACK = 1455, "/auth/callback"
BLUE, RESET = "\033[94m", "\033[0m"
FLOWS = ("device_code", "browser")
REUSED = ("Codex refresh token was already consumed by another client (e.g. Codex CLI or VS Code extension). Run "
          "`codex` in your terminal to generate fresh tokens, then run `hermes auth add openai-codex --type oauth` to "
          "re-authenticate.")
SESSION_NOTE = "(Hermes creates its own session — won't affect Codex CLI or VS Code)"


def failed(message: str, code: str) -> LoginFailed:
    return LoginFailed(message, provider="openai-codex", code=code)


def base_url(environ: Mapping[str, str]) -> str:
    return (environ.get("HERMES_CODEX_BASE_URL") or "").strip().rstrip("/") or BASE_URL


def account_headers(access_token: str) -> dict[str, str]:
    """The workspace the Codex backend reads from a ChatGPT sign-in's token (`main`'s `codex_account_headers`):
    `ChatGPT-Account-ID` from `chatgpt_account_id`, and `x-openai-internal-codex-residency` from
    `chatgpt_data_residency` (else `chatgpt_compute_residency`), without which a residency-enforced workspace
    answers 401. A token that does not decode gives none (the request then fails as the server decides)."""
    parts = access_token.split(".") if isinstance(access_token, str) else []
    if len(parts) < 2:
        return {}
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, binascii.Error):
        return {}
    claims = payload.get("https://api.openai.com/auth") if isinstance(payload, dict) else None
    if not isinstance(claims, dict):
        return {}
    headers: dict[str, str] = {}
    if isinstance(account := claims.get("chatgpt_account_id"), str) and account:
        headers["ChatGPT-Account-ID"] = account
    residency = claims.get("chatgpt_data_residency") or claims.get("chatgpt_compute_residency")
    if isinstance(residency, str) and residency.strip():
        headers["x-openai-internal-codex-residency"] = residency.strip()
    return headers


def _post(console: Console, post: Post, request: TokenRequest, what: str, code: str) -> TokenReply:
    """One login POST; a dropped connection is tried three times in all."""
    for attempt in (1, 2, 3):
        try:
            return post(request)
        except (NotSent, Unreachable, OSError) as error:
            if attempt == 3:
                raise failed(f"{what}: {error}", code) from error
            console.sleep(seconds(attempt))
    raise AssertionError("unreachable")


def _throttled(reply: TokenReply, during: str = "") -> LoginFailed:
    after = retry_after(reply)
    hint = f" Try again in about {int(after)}s." if after is not None else " Wait a minute and run the login again."
    return failed(
        f"OpenAI is rate-limiting Codex login requests (HTTP 429){during}. This is a temporary throttle on "
        f"OpenAI's side, not a credential problem.{hint}",
        "codex_rate_limited",
    )


def _user_code(console: Console, post: Post) -> dict[str, Any]:
    request = json_body(f"{ISSUER}/api/accounts/deviceauth/usercode", {"client_id": CLIENT_ID}, seconds(15.0))
    reply = _post(console, post, request, "Failed to request device code", "device_code_request_failed")
    for attempt in (1, 2, 3):
        if reply.status != 429:
            break
        after = retry_after(reply)
        delay = max(1, min(int(after if after is not None else 2**attempt), 60))
        console.say(f"OpenAI is rate-limiting login requests (429); retrying in {delay}s...")
        console.sleep(seconds(delay))
        reply = _post(console, post, request, "Failed to request device code", "device_code_request_failed")
    if reply.status == 429:
        raise _throttled(reply)
    if reply.status != 200:
        raise failed(f"Device code request returned status {reply.status}.", "device_code_request_error")
    data = reply_json(reply) or {}
    data["interval"] = max(3, int(data.get("interval", "5")))
    if not data.get("user_code", "") or not data.get("device_auth_id", ""):
        raise failed("Device code response missing required fields.", "device_code_incomplete")
    return data


def _wait_for_code(console: Console, post: Post, data: dict[str, Any]) -> dict[str, Any]:
    start, blips = console.monotonic(), 0
    while console.monotonic() - start < 15 * 60:
        console.sleep(data["interval"])
        request = json_body(
            f"{ISSUER}/api/accounts/deviceauth/token",
            {"device_auth_id": data["device_auth_id"], "user_code": data["user_code"]},
            seconds(15.0),
        )
        try:
            reply = post(request)
        except (NotSent, Unreachable, OSError) as error:
            blips += 1
            if blips >= 6:
                raise failed(
                    f"Device auth polling request failed after {blips} consecutive transport errors: {error}",
                    "device_code_poll_error",
                ) from error
            console.say("Transient network error while waiting for sign-in; retrying...")
            continue
        blips = 0
        if reply.status == 200:
            return reply_json(reply) or {}
        if reply.status not in (403, 404):
            raise failed(f"Device auth polling returned status {reply.status}.", "device_code_poll_error")
    raise failed("Login timed out after 15 minutes.", "device_code_timeout")


def _exchange(console: Console, post: Post, code: str, redirect_uri: str, verifier: str) -> dict[str, Any]:
    request = form(
        TOKEN_URL,
        {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "client_id": CLIENT_ID,
            "code_verifier": verifier,
        },
        seconds(15.0),
    )
    reply = _post(console, post, request, "Token exchange failed", "token_exchange_failed")
    if reply.status == 429:
        raise _throttled(reply, " during token exchange")
    if reply.status != 200:
        raise failed(f"Token exchange returned status {reply.status}.", "token_exchange_error")
    tokens = reply_json(reply) or {}
    if not tokens.get("access_token", ""):
        raise failed("Token exchange did not return an access_token.", "token_exchange_no_access_token")
    return tokens


def _creds(console: Console, tokens: Mapping[str, object], source: str) -> dict[str, Any]:
    return {
        "tokens": {"access_token": tokens.get("access_token", ""), "refresh_token": tokens.get("refresh_token", "")},
        "base_url": base_url(console.environ),
        "last_refresh": z_time(console.now()),
        "auth_mode": "chatgpt",
        "source": source,
    }


def device_login(console: Console, post: Post) -> dict[str, Any]:
    data = _user_code(console, post)
    console.show(DeviceCode(f"{ISSUER}/codex/device", str(data["user_code"]), seconds(15 * 60)))
    console.say("To continue, follow these steps:\n")
    console.say("  1. Open this URL in your browser:")
    console.say(f"     {BLUE}{ISSUER}/codex/device{RESET}\n")
    console.say("  2. Enter this code:")
    console.say(f"     {BLUE}{data['user_code']}{RESET}\n")
    console.say("Waiting for sign-in... (press Ctrl+C to cancel)")
    code = _wait_for_code(console, post, data)
    if not code.get("authorization_code", "") or not code.get("code_verifier", ""):
        raise failed(
            "Device auth response missing authorization_code or code_verifier.", "device_code_incomplete_exchange"
        )
    tokens = _exchange(
        console, post, code["authorization_code"], f"{ISSUER}/deviceauth/callback", code["code_verifier"]
    )
    return _creds(console, tokens, "device-code")


class PortBusy(Exception):
    """Port 1455 is taken: the browser login cannot receive OpenAI's redirect."""


def browser_login(console: Console, post: Post, *, open_browser: bool, timeout: Seconds | None) -> dict[str, Any]:
    verifier, state = pkce_verifier(), secrets.token_urlsafe(32)
    try:
        server = Loopback("127.0.0.1", PORT, CALLBACK, callback_page("OpenAI Codex"))
    except OSError as error:
        raise PortBusy(str(error)) from error
    redirect = f"http://localhost:{server.port}{CALLBACK}"
    url = query_url(
        f"{ISSUER}/oauth/authorize",
        {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "redirect_uri": redirect,
            "scope": "openid profile email offline_access",
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "id_token_add_organizations": "true",
            "state": state,
        },
    )
    for line in (
        "",
        "Signing in to OpenAI Codex (browser authorization)...",
        SESSION_NOTE,
        "",
        f"Open this URL to authorize Hermes:\n  {url}\n",
    ):
        console.say(line)
    ssh_hint(console, redirect)
    if open_browser and console.graphical:
        try:
            opened = console.open_url(url)
        except Exception:
            opened = False
        console.say(
            "Browser opened for OpenAI authorization."
            if opened
            else "Could not open the browser automatically; use the URL above."
        )
    wait = timeout or seconds(300.0)
    console.say(f"Waiting for the OpenAI callback on {redirect} (timeout {int(wait)}s, Ctrl+C to cancel)...")
    console.show(Redirect(url, redirect, wait))
    result = server.wait(wait, console.stop)
    if result is None:
        raise failed("Authorization timed out waiting for the local callback.", "codex_browser_callback_timeout")
    if result.get("error"):
        detail = result.get("error_description") or result["error"]
        raise failed(f"OpenAI authorization failed: {detail}", "codex_browser_auth_denied")
    if not hmac.compare_digest(str(result.get("state") or ""), state):
        raise failed(
            "Authorization callback state mismatch — the redirect did not come from this login. Aborting.",
            "codex_browser_state_mismatch",
        )
    code = str(result.get("code") or "").strip()
    if not code:
        raise failed("Authorization callback did not carry a code.", "codex_browser_no_code")
    console.say("Exchanging the authorization code for Codex tokens...")
    return _creds(console, _exchange(console, post, code, redirect, verifier), "loopback_pkce")


def ssh_hint(console: Console, redirect: str, docs: str = "") -> None:
    """On a remote machine the browser's redirect needs a tunnel back to this port."""
    import socket
    from urllib.parse import urlparse

    if not console.remote:
        return
    parsed = urlparse(redirect)
    if (parsed.hostname or "") not in ("127.0.0.1", "::1", "localhost") or not parsed.port:
        return
    try:
        host = socket.gethostname() or "<this-host>"
    except OSError:
        host = "<this-host>"
    user = console.environ.get("USER") or console.environ.get("LOGNAME") or "<user>"
    rule = "-" * 60
    console.say(
        f"\n{rule}\nRemote session detected — SSH tunnel required\n{rule}\n"
        f"Hermes is waiting for the OAuth callback on {redirect}\n"
        "but your browser is on a different machine. Run this command\n"
        "in a NEW terminal on your local machine BEFORE opening the URL:\n\n"
        f"  ssh -N -L {parsed.port}:127.0.0.1:{parsed.port} {user}@{host}\n\n"
        "Then open the authorize URL above in your local browser."
    )
    if docs:
        console.say(f"Provider docs:      {docs}")
    console.say(f"SSH/jump-box guide: https://hermes-agent.nousresearch.com/docs/guides/oauth-over-ssh\n{rule}\n")


def sign_in(
    console: Console, post: Post, *, browser: bool, configured_flow: str, open_browser: bool, timeout: Seconds | None
) -> dict[str, Any]:
    """The flow the user asked for (`--browser` or `auth.codex_login_flow`), device code by default."""
    flow = "browser" if browser else (configured_flow.strip().lower() or "device_code")
    if flow not in FLOWS:
        console.say(f"Ignoring unknown auth.codex_login_flow {flow!r} (expected one of {', '.join(FLOWS)}).")
        flow = "device_code"
    if flow == "browser":
        try:
            return browser_login(console, post, open_browser=open_browser, timeout=timeout)
        except PortBusy:
            console.say(
                f"Port {PORT} is already in use (a Codex CLI sign-in may be running). OpenAI only redirects "
                "to that port, so falling back to the device-code login."
            )
            console.say("")
    console.say("Signing in to OpenAI Codex...")
    console.say(SESSION_NOTE)
    console.say("")
    return device_login(console, post)


# Refresh --------------------------------------------------------------------------------------


def read_reply(spec: RefreshSpec, reply: TokenReply) -> Tokens | Refused:
    """auth.openai.com: 200 with a new access token and, when it rotates, a new refresh token."""
    if reply.status == 429:
        after = retry_after(reply)
        return Refused("codex_rate_limited", "Codex token refresh is rate limited.", False, after)
    body = reply_json(reply)
    if reply.status != 200:
        code, message = oauth_error(body)
        dead = code in (
            "invalid_grant",
            "invalid_token",
            "invalid_request",
            "refresh_token_reused",
        ) or reply.status in (401, 403)
        text = f"Codex token refresh failed: {message}" if message else (
            f"Codex token refresh failed with status {reply.status}.")
        return Refused(code or "codex_refresh_failed", REUSED if code == "refresh_token_reused" else text, dead)
    if not isinstance(body, dict):
        # A 200 that is not JSON is a proxy's page, not the token endpoint's answer: keep the pair.
        return Refused("codex_refresh_invalid_json", "Codex token refresh returned invalid JSON.", False)
    access, rotated = body.get("access_token"), body.get("refresh_token")
    if not isinstance(access, str) or not access.strip():
        return Refused(
            "codex_refresh_missing_access_token", "Codex token refresh response was missing access_token.", True
        )
    return Tokens(access.strip(), rotated.strip() if isinstance(rotated, str) and rotated.strip() else "")


SPEC = RefreshSpec(
    provider="openai-codex", token_url=TOKEN_URL, client_id=CLIENT_ID, read=read_reply, tokens_key="tokens"
)
