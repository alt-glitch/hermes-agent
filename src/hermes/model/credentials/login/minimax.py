"""MiniMax OAuth (minimax.io): a user-code sign-in bound by PKCE, and refresh of the stored login.

MiniMax answers the token poll with a `status` (`pending`, `success`, `error`) rather than OAuth
error codes, and gives `expired_in` either as a lifetime in seconds or as an absolute time in
milliseconds (a value above half of now in milliseconds is the latter).
"""

import base64
import hashlib
import json
import secrets
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from hermes.core.units import Seconds, seconds
from hermes.model.credentials.login.flow import Console, LoginFailed, device_instructions, form, reply_json
from hermes.model.credentials.oauth import Post, RefreshSpec, Refused, TokenReply, TokenRequest, Tokens

PORTAL = "https://api.minimax.io"
INFERENCE = "https://api.minimax.io/anthropic"
CLIENT_ID = "78257093-7e40-4613-99e0-527b14b39113"
SCOPE = "group_id profile model.completion"
USER_CODE_GRANT = "urn:ietf:params:oauth:grant-type:user_code"


def failed(message: str, code: str, relogin: bool = False) -> LoginFailed:
    return LoginFailed(message, provider="minimax-oauth", code=code, relogin=relogin)


def expiry_epoch(expired_in: int, now: float) -> float:
    raw = int(expired_in)
    return raw / 1000.0 if raw > int(now * 1000) // 2 else now + max(1, raw)


def expiry_fields(expired_in: Any, now: float) -> dict[str, Any]:
    until = expiry_epoch(int(expired_in), now)
    return {
        "obtained_at": datetime.fromtimestamp(now, UTC).isoformat(),
        "expires_at": datetime.fromtimestamp(until, UTC).isoformat(),
        "expires_in": max(0, int(until - now)),
    }


def _error_text(reply: TokenReply) -> str:
    limit = 16 * 1024
    text = reply.body[:limit].decode("utf-8", "replace")
    return text + ("...[truncated]" if len(reply.body) > limit else "")


REASONS = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    429: "Too Many Requests",
    500: "Internal Server Error",
    502: "Bad Gateway",
    503: "Service Unavailable",
}


def sign_in(console: Console, post: Post, *, open_browser: bool, timeout: Seconds) -> tuple[dict[str, Any], str]:
    """The login's state (`providers.minimax-oauth`) and MiniMax's note to the user, if any."""
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = secrets.token_urlsafe(16)
    console.say("Starting Hermes login via MiniMax (global) OAuth...")
    console.say(f"Portal: {PORTAL}")
    reply = post(
        form(
            f"{PORTAL}/oauth/code",
            {
                "response_type": "code",
                "client_id": CLIENT_ID,
                "scope": SCOPE,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": state,
            },
            timeout,
            headers={"x-request-id": str(uuid.uuid4())},
            same_origin_redirects=True,
        )
    )
    if reply.status != 200:
        raise failed(
            f"MiniMax OAuth authorization failed: {_error_text(reply) or REASONS.get(reply.status, '')}",
            "authorization_failed",
        )
    code = reply_json(reply) or {}
    for name in ("user_code", "verification_uri", "expired_in"):
        if name not in code:
            raise failed(f"MiniMax OAuth response missing field: {name}", "authorization_incomplete")
    if code.get("state") != state:
        raise failed("MiniMax OAuth state mismatch (possible CSRF).", "state_mismatch")
    device_instructions(
        console,
        str(code["verification_uri"]),
        str(code["user_code"]),
        open_browser=open_browser and not console.remote and console.graphical,
    )
    console.say("Waiting for approval...")
    token = _poll(
        console, post, str(code["user_code"]), verifier, int(code["expired_in"]), code.get("interval"), timeout
    )
    login = {
        "provider": "minimax-oauth",
        "region": "global",
        "portal_base_url": PORTAL,
        "inference_base_url": INFERENCE,
        "client_id": CLIENT_ID,
        "scope": SCOPE,
        "token_type": token.get("token_type", "Bearer"),
        "access_token": token["access_token"],
        "refresh_token": token["refresh_token"],
        "resource_url": token.get("resource_url"),
        **expiry_fields(token["expired_in"], console.now()),
    }
    return login, str(token.get("notification_message") or "")


def _poll(
    console: Console, post: Post, user_code: str, verifier: str, expired_in: int, interval_ms: Any, timeout: Seconds
) -> dict[str, Any]:
    deadline = expiry_epoch(expired_in, console.now())
    interval = max(2.0, (int(interval_ms) if interval_ms is not None else 2000) / 1000.0)
    while console.now() < deadline:
        reply = post(
            form(
                f"{PORTAL}/oauth/token",
                {
                    "grant_type": USER_CODE_GRANT,
                    "client_id": CLIENT_ID,
                    "user_code": user_code,
                    "code_verifier": verifier,
                },
                timeout,
                same_origin_redirects=True,
            )
        )
        if reply.status != 200:
            text = _error_text(reply)
            try:
                payload = json.loads(text) if text else {}
            except ValueError:
                payload = {}
            message = (
                (payload.get("base_resp", {}) or {}).get("status_msg") if isinstance(payload, dict) else None
            ) or text
            raise failed(f"MiniMax OAuth error: {message or 'unknown'}", "token_exchange_failed")
        payload = reply_json(reply) if reply.body else {}
        payload = payload if isinstance(payload, dict) else {}
        if payload.get("status") == "error":
            raise failed("MiniMax OAuth reported an error. Please try again later.", "authorization_denied")
        if payload.get("status") == "success":
            if not all(payload.get(k) for k in ("access_token", "refresh_token", "expired_in")):
                raise failed("MiniMax OAuth success payload missing required token fields.", "token_incomplete")
            return payload
        console.sleep(seconds(interval))
    raise failed("MiniMax OAuth timed out before authorization completed.", "timeout")


# Refresh --------------------------------------------------------------------------------------


def refresh_requests(
    spec: RefreshSpec, home: Mapping[str, object], refresh_token: str, user_agent: str, timeout: Seconds, post: Post
) -> tuple[TokenRequest, ...]:
    portal = str(home.get("portal_base_url") or PORTAL).rstrip("/")
    return (
        form(
            f"{portal}/oauth/token",
            {
                "grant_type": "refresh_token",
                "client_id": str(home.get("client_id") or CLIENT_ID),
                "refresh_token": refresh_token,
            },
            seconds(15.0),
            same_origin_redirects=True,
        ),
    )


def read_reply(spec: RefreshSpec, reply: TokenReply) -> Tokens | Refused:
    if reply.status != 200:
        text = _error_text(reply)
        dead = any(m in text.lower() for m in ("invalid_grant", "refresh_token_reused", "invalid_refresh_token"))
        return Refused("refresh_failed", f"MiniMax OAuth refresh failed: {text or REASONS.get(reply.status, '')}", dead)
    payload = reply_json(reply)
    if not isinstance(payload, dict) or payload.get("status") != "success" or not payload.get("access_token"):
        return Refused("refresh_failed", "MiniMax OAuth refresh did not return success.", True)
    return Tokens(
        str(payload["access_token"]),
        str(payload.get("refresh_token") or ""),
        expiry_fields(payload.get("expired_in") or 0, time.time()),
    )


SPEC = RefreshSpec(
    provider="minimax-oauth",
    token_url=f"{PORTAL}/oauth/token",
    client_id=CLIENT_ID,
    read=read_reply,
    expiry="expires_at",
    skew=60.0,
    build=refresh_requests,
    mirror="oauth",
    spent=("expires_at", "expires_in", "obtained_at"),
)
