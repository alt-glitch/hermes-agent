"""xAI Grok OAuth (SuperGrok / Premium+): the device-code sign-in found through OIDC discovery, and refresh.

Endpoints come from `auth.x.ai`'s discovery document and must be https on `x.ai`, so a token never
goes elsewhere. Access tokens last hours; a refresh is due an hour before expiry, or two minutes
before for a token issued for under 45 minutes (so a short token does not refresh on every use).
"""

import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlparse

from hermes.core.units import Seconds, seconds
from hermes.model.credentials.login.flow import (
    DEVICE_GRANT,
    Console,
    DevicePoll,
    LoginFailed,
    Unreachable,
    device_instructions,
    form,
    get,
    poll_device,
    reply_json,
)
from hermes.model.credentials.oauth import (
    NotSent,
    Post,
    RefreshSpec,
    Refused,
    TokenReply,
    TokenRequest,
    Tokens,
    jwt_expiry,
    z_time,
)

ISSUER = "https://auth.x.ai"
DISCOVERY = f"{ISSUER}/.well-known/openid-configuration"
DEVICE_URL = f"{ISSUER}/oauth2/device/code"
CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
SCOPE = "openid profile email offline_access grok-cli:access api:access"
BASE_URL = "https://cli-chat-proxy.grok.com/v1"
# xAI's Grok Build proxy (`BASE_URL`'s host) answers 426 without these (`main` de18c4b415). They go only to
# that exact https origin; a configured `x-grok-client-version` (model.default_headers) replaces the default.
GROK_BUILD_HEADERS: Mapping[str, str] = {
    "X-XAI-Token-Auth": "xai-grok-cli",
    "x-authenticateresponse": "authenticate-response",
    "x-grok-client-mode": "headless",
    "x-grok-client-version": "1.0.67",
    "x-grok-client-identifier": "grok-shell",
}


def grok_build_headers(base_url: str, version: str = "") -> dict[str, str]:
    """The headers a request to *base_url* needs when it is the Grok Build proxy, else none."""
    parsed = urlparse((base_url or "").strip())
    try:
        port = parsed.port
    except ValueError:
        return {}
    if (parsed.scheme != "https" or (parsed.hostname or "").lower() != urlparse(BASE_URL).hostname
            or parsed.username or parsed.password or "\\" in base_url or port not in (None, 443)):
        return {}
    return {**GROK_BUILD_HEADERS, **({"x-grok-client-version": version} if version else {})}


TIER_DENIED = (
    " This OAuth account is not authorized for xAI API access — xAI may be restricting API/OAuth use to "
    "specific SuperGrok tiers despite the in-app subscription being active. Re-logging in won't change "
    "that; set ``XAI_API_KEY`` and switch to ``provider: xai`` (API-key path) if available, or upgrade "
    "your subscription at https://x.ai/grok."
)


def failed(message: str, code: str, relogin: bool = False) -> LoginFailed:
    return LoginFailed(message, provider="xai-oauth", code=code, relogin=relogin)


def _valid(url: str, name: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not (host == "x.ai" or host.endswith(".x.ai"))
        or "@" in parsed.netloc
        or "\\" in url
    ):
        raise failed(f"xAI OIDC discovery returned an untrusted {name}: {url}", "xai_discovery_untrusted")
    return url


def discover(post: Post, timeout: Seconds) -> dict[str, str]:
    try:
        reply = post(get(DISCOVERY, timeout))
    except (NotSent, Unreachable, OSError) as error:
        raise failed(f"xAI OIDC discovery failed: {error}", "xai_discovery_failed") from error
    if reply.status != 200:
        raise failed(f"xAI OIDC discovery returned status {reply.status}.", "xai_discovery_failed")
    payload = reply_json(reply)
    if payload is None:
        raise failed("xAI OIDC discovery returned invalid JSON: response is not JSON", "xai_discovery_invalid_json")
    if not isinstance(payload, dict):
        raise failed("xAI OIDC discovery response was not a JSON object.", "xai_discovery_incomplete")
    found = {k: str(payload.get(k) or "").strip() for k in ("authorization_endpoint", "token_endpoint")}
    if not all(found.values()):
        raise failed("xAI OIDC discovery response was missing required endpoints.", "xai_discovery_incomplete")
    return {k: _valid(v, k) for k, v in found.items()}


def tokens_block(payload: Mapping[str, object], access: str, fallback_refresh: str) -> dict[str, Any]:
    return {
        "access_token": access,
        "refresh_token": str(payload.get("refresh_token") or fallback_refresh).strip(),
        "id_token": str(payload.get("id_token") or "").strip(),
        "expires_in": payload.get("expires_in"),
        "token_type": str(payload.get("token_type") or "Bearer").strip() or "Bearer",
    }


def sign_in(console: Console, post: Post, *, timeout: Seconds, open_browser: bool, base_url: str) -> dict[str, Any]:
    found = discover(post, timeout)
    wait = seconds(max(20.0, timeout))
    reply = post(form(DEVICE_URL, {"client_id": CLIENT_ID, "scope": SCOPE}, wait))
    if reply.status != 200:
        text = reply.body.decode("utf-8", "replace")
        raise failed(
            f"xAI device-code request failed (HTTP {reply.status})." + (f" Response: {text.strip()}" if text else ""),
            "device_code_request_failed",
        )
    data = reply_json(reply) or {}
    missing = [
        k
        for k in ("device_code", "user_code", "verification_uri", "verification_uri_complete", "expires_in", "interval")
        if k not in data
    ]
    if missing:
        raise failed(f"xAI device-code response missing fields: {', '.join(missing)}", "device_code_invalid")
    interval = int(data["interval"])
    device_instructions(
        console,
        str(data.get("verification_uri_complete") or data["verification_uri"]),
        str(data["user_code"]),
        open_browser=open_browser and not console.remote and console.graphical,
        swallow=True,
        expires_in=seconds(float(data.get("expires_in") or 0)) or None,
    )
    console.say(f"Waiting for approval (polling every {max(1, interval)}s)...")
    payload = poll_device(
        console,
        post,
        _poll(found["token_endpoint"], str(data["device_code"]), int(data["expires_in"]), seconds(interval), wait),
    )
    access, refresh_token = str(payload.get("access_token") or ""), str(payload.get("refresh_token") or "")
    return {
        "tokens": tokens_block(payload, access, refresh_token),
        "discovery": found,
        "redirect_uri": "",
        "base_url": base_url,
        "last_refresh": z_time(console.now()),
        "source": "oauth-device-code",
    }


def _poll(token_url: str, device_code: str, expires_in: int, interval: Seconds, timeout: Seconds) -> DevicePoll:
    def success(payload: dict[str, Any]) -> None:
        for name, article in (("access_token", "an"), ("refresh_token", "a")):
            if not payload.get(name):
                raise failed(
                    f"xAI device-code token response did not include {article} {name}.", "xai_device_token_invalid"
                )

    def error(reply: TokenReply, payload: dict[str, Any]) -> Exception:
        description = payload.get("error_description") or payload.get("error") or reply.body.decode("utf-8", "replace")
        return failed(f"xAI device-code token polling failed: {description}", "xai_device_token_failed")

    return DevicePoll(
        request=lambda: form(
            token_url, {"grant_type": DEVICE_GRANT, "client_id": CLIENT_ID, "device_code": device_code}, timeout
        ),
        expires_in=seconds(expires_in),
        interval=seconds(max(1, interval)),
        success=success,
        error=error,
        non_json=lambda _reply: failed(
            "xAI device-code token polling returned a non-JSON error response.", "xai_device_token_failed"
        ),
        timeout=lambda: failed("Timed out waiting for xAI device authorization.", "device_code_timeout"),
    )


# Refresh --------------------------------------------------------------------------------------


def skew_for(spec: RefreshSpec, access_token: str) -> float:
    exp = jwt_expiry(access_token)
    if exp is None:
        return 3600.0
    remaining = exp - time.time()
    return 120.0 if 0 < remaining <= 45 * 60 else 3600.0


def refresh_requests(
    spec: RefreshSpec, home: Mapping[str, object], refresh_token: str, user_agent: str, timeout: Seconds, post: Post
) -> tuple[TokenRequest, ...]:
    known = home.get("discovery") if isinstance(home.get("discovery"), Mapping) else {}
    endpoint = str(known.get("token_endpoint") or "").strip() if isinstance(known, Mapping) else ""
    try:
        endpoint = _valid(endpoint, "token_endpoint") if endpoint else discover(post, timeout)["token_endpoint"]
    except LoginFailed as error:
        raise OSError(str(error)) from error
    return (
        form(
            endpoint,
            {"grant_type": "refresh_token", "client_id": CLIENT_ID, "refresh_token": refresh_token},
            seconds(max(5.0, timeout)),
        ),
    )


def read_reply(spec: RefreshSpec, reply: TokenReply) -> Tokens | Refused:
    if reply.status != 200:
        detail = reply.body.decode("utf-8", "replace").strip()
        suffix = f" Response: {detail}" if detail else ""
        if reply.status == 403:
            return Refused(
                "xai_oauth_tier_denied", "xAI token refresh failed with HTTP 403." + suffix + TIER_DENIED, False
            )
        return Refused("xai_refresh_failed", "xAI token refresh failed." + suffix, reply.status in (400, 401))
    payload = reply_json(reply)
    if not isinstance(payload, dict):
        return Refused("xai_refresh_invalid_response", "xAI token refresh response was not a JSON object.", False)
    access = str(payload.get("access_token") or "").strip()
    if not access:
        return Refused("xai_refresh_missing_access_token", "xAI token refresh response was missing access_token.", True)
    block = tokens_block(payload, access, "")
    extra = {k: block[k] for k in ("id_token", "expires_in", "token_type") if block[k]}
    return Tokens(access, block["refresh_token"], extra)


SPEC = RefreshSpec(
    provider="xai-oauth",
    token_url=f"{ISSUER}/oauth2/token",
    client_id=CLIENT_ID,
    read=read_reply,
    tokens_key="tokens",
    build=refresh_requests,
    skew_for=skew_for,
)
