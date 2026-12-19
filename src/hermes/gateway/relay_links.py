"""Team Gateway account links for a gateway's launch profile.

Only the gateway talks to the connector. A poll handle belongs to this profile and
never accepts an arbitrary code from a client. Account management is independent
of the connector's message stream.
"""

import base64
import hmac
import json
import math
import re
import secrets
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from hermes.core.profiles.ownership import ProfileOwner
from hermes.core.secret import Secret
from hermes.gateway.config import _explicit
from hermes.gateway.pairing import qr_matrix
from hermes.gateway.platform_fields import RELAY_NOTICE, exclusive_relay
from hermes.rpc import messaging as msg
from hermes.rpc.server import Fail

_UNAVAILABLE = "Team Gateway is unavailable. Check the connector and try again."
_MANAGED = "Use Nous Portal to manage this agent's accounts."
_MESSAGES = {
    401: "Team Gateway no longer accepts the gateway credentials. Restart the gateway to reconnect.",
    403: "Team Gateway is not set up for this platform.",
    409: "The gateway is not bound to Team Gateway yet. Restart the gateway and try again.",
}


@dataclass(frozen=True, slots=True)
class _Invitation:
    platform: str
    code: str = field(repr=False)
    before: frozenset[str]
    expires: float


def _text(raw: object) -> str:
    return raw.strip() if isinstance(raw, str) else ""


def _base(raw: str) -> str:
    parsed = urlsplit(raw.rstrip("/"))
    scheme = {"wss": "https", "ws": "http"}.get(parsed.scheme, parsed.scheme)
    local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not parsed.hostname or parsed.username is not None or parsed.password is not None or
            parsed.fragment or parsed.query or "\\" in raw or not raw.isprintable() or
            (scheme != "https" and not (local and scheme == "http"))):
        raise ValueError("Invalid Team Gateway URL")
    return parsed._replace(scheme=scheme, path=parsed.path.removesuffix("/relay")).geturl()


def _bot(platform: str, entry: object, code: str) -> str | None:
    if not isinstance(entry, Mapping):
        return None
    user = _text(entry.get("username")).lstrip("@")
    bot = _text(entry.get("botId"))
    if platform == "telegram" and re.fullmatch(r"[a-zA-Z0-9_]{1,64}", user):
        return f"https://t.me/{user}"
    if platform == "discord" and re.fullmatch("[0-9]{1,32}", bot):
        return f"https://discord.com/users/{bot}"
    if platform == "whatsapp":
        number = re.sub("[^0-9]", "", _text(entry.get("waNumber")) or bot)
        if number and len(number) <= 32:
            return f"https://wa.me/{number}?text={quote('/link ' + code)}"
    return None


def _expires(value: object) -> float:
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value).timestamp()
        except (ValueError, OverflowError, OSError):
            raise Fail("internal", "Team Gateway sent an invalid expiry.") from None
    if value is None:
        # Older connectors control expiry through /manage/link/state alone.
        return time.time() + 600
    if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
        try:
            stamp = value / 1000 if value >= 1e12 else float(value)
            if math.isfinite(stamp):
                return stamp
        except OverflowError:
            pass
    raise Fail("internal", "Team Gateway sent an invalid expiry.")


def require_current(owner: ProfileOwner) -> None:
    if reason := owner.problem():
        raise Fail("conflict", reason)


class RelayLinks:
    direct_notice = RELAY_NOTICE

    def __init__(self, profile: Path, env: Mapping[str, str], user: Mapping[str, object], *,
                 launch: bool, owner: ProfileOwner | None = None) -> None:
        gateway = user.get("gateway")
        block = gateway if isinstance(gateway, Mapping) else {}

        def get(key: str) -> str:
            return env.get(f"GATEWAY_RELAY_{key.upper()}", "").strip() or _text(block.get(f"relay_{key}"))

        self._owner = owner or ProfileOwner.bind(profile)
        self._environment = env
        active = launch and _explicit(user, "relay") is not False
        self._url = get("url") if active else ""
        self.identity = get("id")
        self._secret = Secret(get("secret"))
        self.exclusive = launch and exclusive_relay(env, user)
        names = env.get("GATEWAY_RELAY_PLATFORMS", "").split(",") if self._url else []
        supported = {"telegram", "slack", "discord", "whatsapp"}
        self.platforms = frozenset(p.strip() for p in names if p.strip() in supported)
        try:
            bots = json.loads(env.get("GATEWAY_RELAY_BOT_IDS", "{}"))
        except ValueError:
            bots = {}
        self._bots = bots if isinstance(bots, dict) else {}
        self.identities: dict[str, str] = {}
        if self.exclusive:
            for name in map(str.strip, names):
                bot = self._bots.get(name)
                if name in self.platforms and isinstance(bot, Mapping):
                    identifier = _text(bot.get("botId"))
                    if identifier:
                        self.identities[name] = identifier
        self.transport_state = "connecting"
        self._pending: dict[str, _Invitation] = {}
        self._lock = threading.Lock()

    def direct_blocked(self, platform: str) -> bool:
        return self.exclusive and platform not in {"loopback", "webhook", "api_server"}

    def notice(self, platform: str) -> str:
        if platform not in self.identities:
            return self.direct_notice
        if self.transport_state == "connected":
            return "Team Gateway is connected for text messages. Direct messaging is disabled."
        if self.transport_state == "fatal":
            return "Team Gateway cannot relay messages. Check the gateway status and restart after provisioning."
        return "Waiting for Team Gateway to connect. Direct messaging is disabled."

    def socket_url(self) -> str:
        base = urlsplit(_base(self._url))
        return base._replace(scheme="wss" if base.scheme == "https" else "ws").geturl() + "/relay"

    def media_url(self) -> str:
        """Where a file is uploaded for the connector to send by reference (the contract's `POST /relay/media`;
        `<media_url>/<id>` names it)."""
        return _base(self._url) + "/relay/media"

    def authorization(self) -> str:
        require_current(self._owner)
        if not self.identity or not self._secret:
            raise Fail("conflict", "This instance has not been provisioned for Team Gateway.")
        signed = f"{self.identity}:{int(time.time()) + 300}"
        digest = hmac.digest(self._secret.reveal().encode(), signed.encode(), "sha256").hex()
        bearer = base64.urlsafe_b64encode(f"{signed}:{digest}".encode()).decode().rstrip("=")
        return f"Bearer {bearer}"

    def _request(self, path: str, data: Mapping[str, object] | None = None) -> dict[str, object]:
        import httpx

        try:
            url = _base(self._url) + "/manage/" + path
            with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
                result = client.request("GET" if data is None else "POST", url, json=data,
                                        headers={"Authorization": self.authorization()})
                require_current(self._owner)
                if result.status_code == 404 and path == "access/list":
                    return {"managedBy": "connector"}
                if not result.is_success:
                    raise Fail("internal", _MESSAGES.get(result.status_code, _UNAVAILABLE))
                decoded = result.json() if result.content else {}
        except (ValueError, httpx.HTTPError, httpx.InvalidURL):
            raise Fail("internal", _UNAVAILABLE) from None
        if not isinstance(decoded, dict):
            raise Fail("internal", _UNAVAILABLE)
        return decoded

    def _portal(self) -> str:
        from hermes.model.credentials import AuthStore
        from hermes.model.credentials.login import nous

        require_current(self._owner)
        stored = AuthStore.at(self._owner.path).read().provider_state("nous")
        url = nous.portal_of(stored or {}, self._environment)
        try:
            return _base(url) + "/agents"
        except ValueError:
            return nous.PORTAL + "/agents"

    def accounts(self, platform: str) -> msg.RelayAccounts:
        if platform not in self.platforms:
            raise Fail("unsupported", "Team Gateway does not serve this platform on this profile.")
        reply = self._request("link-status", {"platforms": [platform]})
        rows = reply.get("statuses")
        if not isinstance(rows, list):
            raise Fail("internal", _UNAVAILABLE)
        snapshots = [row for row in rows if isinstance(row, Mapping) and row.get("platform") == platform]
        # An absent snapshot could hide an old account that would look newly linked on the next poll.
        if not snapshots:
            raise Fail("internal", _UNAVAILABLE)
        linked: dict[str, msg.RelayAccount] = {}
        for row in snapshots:
            accounts = row.get("accounts")
            if not isinstance(accounts, list):
                raise Fail("internal", _UNAVAILABLE)
            for entry in accounts:
                if not isinstance(entry, Mapping) or not (user := _text(entry.get("platformUserId"))):
                    raise Fail("internal", _UNAVAILABLE)
                handle = _text(entry.get("handle")).lstrip("@")
                label = _text(entry.get("displayName")) or (f"@{handle}" if handle else user)
                linked[user] = msg.RelayAccount(user, label)
        owner: Literal["portal", "connector", "unknown"] = "unknown"
        try:
            authority = self._request("access/list").get("managedBy")
        except Fail:
            authority = None
        require_current(self._owner)
        if authority == "portal":
            owner = "portal"
        elif authority == "connector":
            owner = "connector"
        return msg.RelayAccounts(owner, self._portal() if owner == "portal" else None, tuple(linked.values()))

    def _editable(self, platform: str) -> frozenset[str]:
        current = self.accounts(platform)
        if current.managed_by != "connector":
            raise Fail("conflict", _MANAGED if current.managed_by == "portal" else _UNAVAILABLE)
        return frozenset(row.user for row in current.accounts)

    def invite(self, platform: str) -> msg.RelayInvitation:
        before = self._editable(platform)
        reply = self._request("link", {"platform": platform})
        code, expires = _text(reply.get("code")), _expires(reply.get("expiresAt"))
        if not re.fullmatch("[a-zA-Z0-9_-]{1,128}", code) or expires <= time.time():
            raise Fail("internal", "Team Gateway did not issue an active link code.")
        link = _bot(platform, self._bots.get(platform), code)
        ticket = secrets.token_urlsafe(24)
        qr = qr_matrix(link) if link else ()
        with self._lock:
            require_current(self._owner)
            now = time.time()
            if expires <= now:
                raise Fail("internal", "Team Gateway did not issue an active link code.")
            self._pending = {k: v for k, v in self._pending.items() if v.expires > now}
            self._pending[ticket] = _Invitation(platform, code, before, expires)
        return msg.RelayInvitation(ticket, f"/link {code}", expires, link, qr)

    def poll(self, ticket: str) -> msg.RelayProgress:
        with self._lock:
            invitation = self._pending.get(ticket)
            if invitation is None or invitation.expires <= time.time():
                self._pending.pop(ticket, None)
                return msg.RelayProgress("expired")
        state = self._request("link/state", {"code": invitation.code}).get("state")
        if state == "pending":
            result = msg.RelayProgress("pending")
        elif state == "refused":
            result = msg.RelayProgress("refused")
        elif state == "inactive":
            after = self.accounts(invitation.platform)
            new = any(row.user not in invitation.before for row in after.accounts)
            result = msg.RelayProgress("linked" if new else "inactive")
        else:
            raise Fail("internal", _UNAVAILABLE)
        with self._lock:
            # The request may have crossed expiry or a competing poll that consumed this ticket.
            if self._pending.get(ticket) is not invitation:
                return msg.RelayProgress("expired")
            if invitation.expires <= time.time():
                result = msg.RelayProgress("expired")
            if result.state != "pending":
                del self._pending[ticket]
            return result

    def unlink(self, platform: str, user: str) -> None:
        if user not in self._editable(platform):
            raise Fail("not_found", "This account is no longer linked to this platform.")
        self._request("unlink", {"platform": platform, "platformUserId": user})
