"""Anthropic (Claude Pro/Max): Hermes' own PKCE sign-in, Claude Code's login file, and their refresh.

The sign-in opens claude.ai's authorize page; Anthropic shows a code (`code#state`) the user pastes
back. Claude Code keeps its login in `~/.claude/.credentials.json` (`claudeAiOauth`, or under
`CLAUDE_CONFIG_DIR`); Hermes borrows it when external logins are adopted, and after a refresh writes
the new pair back in the file's own shape so Claude Code keeps working. Hermes' own earlier login is
`<home>/.anthropic_oauth.json`. A refresh tries platform.claude.com, then console.anthropic.com, unless
the first says the grant is dead.
"""

from __future__ import annotations

import base64
import math
import secrets
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from hermes.core.json import as_int, as_strings
from hermes.core.units import Seconds, seconds
from hermes.model.credentials.login._flow import Console, OpenPage, json_body, query_url, reply_json
from hermes.model.credentials.oauth import (
    FileSite,
    OtherCopy,
    Places,
    Post,
    RefreshSpec,
    Refused,
    TokenReply,
    TokenRequest,
    Tokens,
    form_request,
    read_file,
)

CLIENT_ID = "9d1c250a-e61b-44d9-88ed-5944d1962f5e"
AUTHORIZE = "https://claude.ai/oauth/authorize"
REDIRECT = "https://console.anthropic.com/oauth/code/callback"
SCOPES = "org:create_api_key user:profile user:inference"
TOKEN_URLS = ("https://platform.claude.com/v1/oauth/token", "https://console.anthropic.com/v1/oauth/token")
USER_AGENT = "axios/1.7.9"
BASE_URL = "https://api.anthropic.com"
DEAD = frozenset({"invalid_grant", "invalid_token", "refresh_token_reused"})
BANNER = (
    "",
    "Authorize Hermes with your Claude Pro/Max subscription.",
    "",
    "╭─ Claude Pro/Max Authorization ────────────────────╮",
    "│                                                   │",
    "│  Open this link in your browser:                  │",
    "╰───────────────────────────────────────────────────╯",
    "",
)


def _verifier() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


def expires_at_ms(expires_in: Any, now: float) -> int:
    seconds = expires_in if isinstance(expires_in, int | float) and not isinstance(expires_in, bool) else 3600
    seconds = seconds if math.isfinite(seconds) and 0 < seconds <= 10 * 365 * 86400 else 3600
    return int(now * 1000) + int(seconds * 1000)


def sign_in(console: Console, post: Post) -> dict[str, Any] | None:
    """The paste-code PKCE login; None (after saying why) when it did not end in tokens."""
    from hermes.model.credentials.login._flow import pkce_challenge

    verifier, state = _verifier(), secrets.token_urlsafe(32)
    url = query_url(
        AUTHORIZE,
        {
            "code": "true",
            "client_id": CLIENT_ID,
            "response_type": "code",
            "redirect_uri": REDIRECT,
            "scope": SCOPES,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "state": state,
        },
    )
    for line in BANNER:
        console.say(line)
    console.say(f"  {url}")
    console.say("")
    if console.graphical:
        try:
            console.open_url(url)
            console.say("  (Browser opened automatically)")
        except Exception:
            pass
    console.show(OpenPage(url))
    console.say("\nAfter authorizing, you'll see a code. Paste it below.\n")
    try:
        pasted = console.ask("Authorization code: ").strip()
    except KeyboardInterrupt, EOFError:
        return None
    if not pasted:
        console.say("No code entered.")
        return None
    code, _, received = pasted.partition("#")
    if received != state:
        return None
    fields = {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": code,
        "state": received,
        "redirect_uri": REDIRECT,
        "code_verifier": verifier,
    }
    try:
        reply = _first_answer(post, fields, seconds(15.0))
    except Exception as error:
        console.say(f"Token exchange failed: {error}")
        return None
    if reply.status != 200:
        console.say(f"Token exchange failed: {_exchange_error(reply)}")
        return None
    body = reply_json(reply)
    if not isinstance(body, dict) or not body.get("access_token"):
        console.say("No access token in response.")
        return None
    return {
        "access_token": body["access_token"],
        "refresh_token": body.get("refresh_token") or "",
        "expires_at_ms": expires_at_ms(body.get("expires_in"), console.now()),
    }


def _exchange_error(reply: TokenReply) -> str:
    body = reply_json(reply)
    body = body if isinstance(body, dict) else {}
    code, description = str(body.get("error") or ""), str(body.get("error_description") or "")
    return f"Anthropic token exchange failed: HTTP {reply.status} {code or 'error'}" + (
        f" ({description})" if description else ""
    )


def _first_answer(post: Post, fields: Mapping[str, Any], timeout: Seconds) -> TokenReply:
    """POST to each token endpoint in turn until one answers for good."""
    reply: TokenReply | None = None
    for url in TOKEN_URLS:
        reply = post(json_body(url, fields, timeout, headers={"User-Agent": USER_AGENT}))
        error = reply_json(reply)
        dead = reply.status in (400, 401) and isinstance(error, dict) and error.get("error") in DEAD
        if reply.status == 200 or dead:
            return reply
    assert reply is not None
    return reply


# Refresh --------------------------------------------------------------------------------------


def refresh_requests(
    spec: RefreshSpec, home: Mapping[str, Any], refresh_token: str, user_agent: str, timeout: Seconds, post: Post
) -> tuple[TokenRequest, ...]:
    """Hermes' own logins refresh with a JSON body, Claude Code's with a form, as `main` sends them."""
    as_json = str(home.get("source") or "").endswith("hermes_pkce")
    fields = {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": CLIENT_ID}
    requests = []
    for url in TOKEN_URLS:
        if as_json:
            requests.append(json_body(url, fields, seconds(10.0), headers={"User-Agent": USER_AGENT}))
        else:
            base = form_request(spec, refresh_token, USER_AGENT, seconds(10.0))
            requests.append(TokenRequest(url, base.headers, base.body, base.timeout))
    return tuple(requests)


def read_reply(spec: RefreshSpec, reply: TokenReply) -> Tokens | Refused:
    body = reply_json(reply)
    if reply.status != 200:
        error = body if isinstance(body, dict) else {}
        code = str(error.get("error") or "")
        dead = reply.status in (400, 401) and code in DEAD
        return Refused(
            code or "anthropic_refresh_failed",
            _exchange_error(reply).replace("exchange", "refresh", 1),
            dead,
            try_next=not dead,
        )
    if not isinstance(body, dict) or not body.get("access_token"):
        return Refused(
            "anthropic_refresh_missing_access_token", "Anthropic refresh response was missing access_token", True
        )
    extra: dict[str, Any] = {"expires_at_ms": expires_at_ms(body.get("expires_in"), time.time())}
    if isinstance(body.get("scope"), str) and body["scope"].strip():
        extra["scopes"] = body["scope"].split()
    return Tokens(str(body["access_token"]), str(body.get("refresh_token") or ""), extra)


def claude_code_path(places: Places) -> Path | None:
    override = (places.environ.get("CLAUDE_CONFIG_DIR") or "").strip()
    return (Path(override).expanduser() if override else places.user_home / ".claude") / ".credentials.json"


def _claude_read(data: Mapping[str, Any]) -> tuple[str, str, float | None]:
    record = data.get("claudeAiOauth")
    record = record if isinstance(record, Mapping) else {}
    expires = record.get("expiresAt")
    seconds = (
        expires / 1000 if isinstance(expires, int | float) and not isinstance(expires, bool) and expires > 0 else None
    )
    return str(record.get("accessToken") or ""), str(record.get("refreshToken") or ""), seconds


def _claude_write(data: dict[str, Any], tokens: Tokens, now: float) -> None:
    record = data.get("claudeAiOauth")
    record = dict(record) if isinstance(record, Mapping) else {}
    record.pop("refreshTokenExpiresAt", None)
    record.update(
        accessToken=tokens.access_token,
        refreshToken=tokens.refresh_token or record.get("refreshToken", ""),
        expiresAt=as_int(tokens.extra.get("expires_at_ms")) or 0,
    )
    if scopes := as_strings(tokens.extra.get("scopes")):
        record["scopes"] = list(scopes)
    data["claudeAiOauth"] = record


def _hermes_read(data: Mapping[str, Any]) -> tuple[str, str, float | None]:
    expires = data.get("expiresAt")
    seconds = (
        expires / 1000 if isinstance(expires, int | float) and not isinstance(expires, bool) and expires > 0 else None
    )
    return str(data.get("accessToken") or ""), str(data.get("refreshToken") or ""), seconds


def _hermes_write(data: dict[str, Any], tokens: Tokens, now: float) -> None:
    data.clear()
    data.update(
        accessToken=tokens.access_token,
        refreshToken=tokens.refresh_token or None,
        expiresAt=tokens.extra.get("expires_at_ms"),
    )


def _valid(record: Mapping[str, object], now: float) -> bool:
    """`main`'s `is_claude_code_token_valid`: unexpired with a minute to spare; no expiry = a managed key."""
    expires = record.get("expiresAt")
    if isinstance(expires, int | float) and not isinstance(expires, bool) and expires > 0:
        return now * 1000 < expires - 60_000
    return bool(record.get("accessToken"))


def claude_code_document(places: Places) -> dict[str, Any] | None:
    """Claude Code's login as `main` reads it: the Keychain item's and the file's, the only unexpired one
    when one is, else the later `expiresAt` (Claude Code refreshes one copy and not the other)."""
    import time

    from hermes.model.credentials.keychain import Unreadable

    path = claude_code_path(places)
    on_file = read_file(path) if path else None
    try:
        item = places.keychain.find() if places.keychain is not None else None
    except Unreadable:
        item = None
    held: list[tuple[dict[str, Any], Mapping[str, object]]] = []
    for document in (dict(item.payload) if item is not None else None, on_file):
        record = document.get("claudeAiOauth") if isinstance(document, dict) else None
        if isinstance(document, dict) and isinstance(record, Mapping) and record.get("accessToken"):
            held.append((document, record))
    if len(held) < 2:
        return held[0][0] if held else on_file
    now = time.time()
    (first_doc, first), (second_doc, second) = held
    if _valid(first, now) != _valid(second, now):
        return first_doc if _valid(first, now) else second_doc
    return first_doc if _expiry(first) >= _expiry(second) else second_doc


def _expiry(record: Mapping[str, object]) -> float:
    value = record.get("expiresAt")
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _keychain_guard(places: Places, refresh_token: str) -> str:
    """Why spending *refresh_token* would strand Claude Code (`main`'s `claude_code_keychain_blocks_refresh`)."""
    from hermes.model.credentials.keychain import Unreadable, command_line

    if places.keychain is None:
        return ""
    try:
        item = places.keychain.find()
    except Unreadable as error:
        path = claude_code_path(places)
        data = read_file(path) if path else None
        record = data.get("claudeAiOauth") if data else None
        held = isinstance(record, Mapping) and record.get("refreshToken") == refresh_token
        return f"Claude Code's Keychain item could not be read ({error}); refreshing would strand it." if held else ""
    record = item.payload.get("claudeAiOauth") if item else None
    if item is None or not (isinstance(record, Mapping) and record.get("refreshToken") == refresh_token):
        return ""
    long = len(command_line(item.account, item.payload).encode("utf-8")) + 512 > 4096
    return "Claude Code's Keychain item is too large to update in place; refreshing would strand it." if long else ""


def _keychain_mirror(places: Places, tokens: Tokens, spent: str, now: float) -> None:
    """Put the rotated pair into the Keychain item that held the spent one, keeping its metadata."""
    from hermes.model.credentials.keychain import Unreadable

    if places.keychain is None:
        return
    try:
        item = places.keychain.find()
        record = item.payload.get("claudeAiOauth") if item else None
        if item is None or not (isinstance(record, Mapping) and record.get("refreshToken") == spent):
            return
        payload = dict(item.payload)
        _claude_write(payload, tokens, now)
        places.keychain.update(item, payload)
    except Unreadable:
        return  # the file holds the rotated pair; Claude Code re-reads it there


CLAUDE_CODE = FileSite(locate=claude_code_path, read=_claude_read, write=_claude_write,
                       other=OtherCopy(claude_code_document, _keychain_guard, _keychain_mirror))
HERMES_PKCE = FileSite(
    locate=lambda places: places.home / ".anthropic_oauth.json", read=_hermes_read, write=_hermes_write, owned=True
)
SPEC = RefreshSpec(
    provider="anthropic",
    token_url=TOKEN_URLS[0],
    client_id=CLIENT_ID,
    read=read_reply,
    expiry="expires_at_ms",
    build=refresh_requests,
    mirror="",
    files={"claude_code": CLAUDE_CODE, "hermes_pkce": HERMES_PKCE},
)
