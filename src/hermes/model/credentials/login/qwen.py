"""Qwen OAuth: the Qwen CLI's login file (`~/.qwen/oauth_creds.json`), adopted as is, and its refresh.

There is no sign-in here: Qwen's own OAuth was discontinued on 2026-04-15 and the current Qwen CLI no
longer writes the file, so Hermes can only adopt a login an older CLI left behind. A refresh rewrites
the file with exactly the five keys the CLI reads, sorted.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.model.credentials.login._flow import LoginFailed, reply_json
from hermes.model.credentials.oauth import FileSite, RefreshSpec, Refused, TokenReply, Tokens

TOKEN_URL = "https://chat.qwen.ai/api/v1/oauth2/token"
CLIENT_ID = "f0304373b74a44d2b584a3fb70ca9e56"
BASE_URL = "https://portal.qwen.ai/v1"
DISCONTINUED = (
    "Qwen OAuth was discontinued on 2026-04-15 and current Qwen CLI no longer creates "
    "~/.qwen/oauth_creds.json. Pick an API-key provider in `hermes model` instead: Alibaba Cloud (Token "
    "Plan), Alibaba Cloud (Coding Plan) or Qwen Cloud."
)


def failed(message: str, code: str) -> LoginFailed:
    return LoginFailed(message, provider="qwen-oauth", code=code)


def base_url(environ: Mapping[str, str]) -> str:
    return (environ.get("HERMES_QWEN_BASE_URL") or "").strip().rstrip("/") or BASE_URL


def path_of(user_home: Path) -> Path:
    return user_home / ".qwen" / "oauth_creds.json"


def adopt(user_home: Path, environ: Mapping[str, str]) -> dict[str, Any]:
    """The CLI's login as `main` reports it (`api_key`, `base_url`, `source`, `expires_at_ms`, `auth_file`)."""
    path = path_of(user_home)
    if not path.exists():
        raise failed(f"Qwen CLI credentials not found. {DISCONTINUED}", "qwen_auth_missing")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise failed(f"Failed to read Qwen CLI credentials from {path}: {error}", "qwen_auth_read_failed") from error
    if not isinstance(data, dict):
        raise failed(f"Invalid Qwen CLI credentials in {path}.", "qwen_auth_invalid")
    token = str(data.get("access_token", "") or "").strip()
    if not token:
        raise failed(f"Qwen OAuth access token missing. {DISCONTINUED}", "qwen_access_token_missing")
    return {
        "provider": "qwen-oauth",
        "base_url": base_url(environ),
        "api_key": token,
        "source": "qwen-cli",
        "expires_at_ms": data.get("expiry_date"),
        "auth_file": str(path),
    }


def read_reply(spec: RefreshSpec, reply: TokenReply) -> Tokens | Refused:
    if reply.status >= 400:
        text = reply.body.decode("utf-8", "replace").strip()
        temporary = reply.status >= 500 or reply.status in (408, 429)
        return Refused(
            "qwen_refresh_unreachable" if temporary else "qwen_refresh_failed",
            f"Qwen OAuth refresh failed. {DISCONTINUED}" + (f" Response: {text}" if text else ""),
            False,
        )
    payload = reply_json(reply)
    if not isinstance(payload, dict) or not str(payload.get("access_token", "") or "").strip():
        return Refused("qwen_refresh_invalid_response", "Qwen OAuth refresh response missing access_token.", False)
    try:
        seconds = int(payload.get("expires_in"))
    except TypeError, ValueError:
        seconds = 6 * 60 * 60
    extra = {
        "expiry_date": int(time.time() * 1000) + max(1, seconds) * 1000,
        "token_type": payload.get("token_type"),
        "resource_url": payload.get("resource_url"),
    }
    return Tokens(str(payload["access_token"]).strip(), str(payload.get("refresh_token") or "").strip(), extra)


def _read(data: Mapping[str, object]) -> tuple[str, str, float | None]:
    expiry = data.get("expiry_date")
    seconds = expiry / 1000 if isinstance(expiry, int) and not isinstance(expiry, bool) else None
    return str(data.get("access_token") or "").strip(), str(data.get("refresh_token") or "").strip(), seconds


def _write(data: dict[str, Any], tokens: Tokens, now: float) -> None:
    old_refresh = str(data.get("refresh_token") or "")
    token_type = str(tokens.extra.get("token_type") or data.get("token_type") or "Bearer").strip() or "Bearer"
    resource = str(tokens.extra.get("resource_url") or data.get("resource_url") or "portal.qwen.ai").strip()
    data.clear()
    data.update(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token or old_refresh,
        token_type=token_type,
        resource_url=resource or "portal.qwen.ai",
        expiry_date=tokens.extra["expiry_date"],
    )


QWEN_CLI = FileSite(locate=lambda places: path_of(places.user_home), read=_read, write=_write, sort_keys=True)
SPEC = RefreshSpec(
    provider="qwen-oauth",
    token_url=TOKEN_URL,
    client_id=CLIENT_ID,
    read=read_reply,
    mirror="",
    files={"qwen-cli": QWEN_CLI},
)
