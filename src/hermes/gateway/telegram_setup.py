"""The Telegram bot creation service. A pairing belongs to one running profile.

The client gets a one-time link and a local handle. Only the gateway holds the service's
poll credential, and the bot credential it receives when Telegram confirms the owner.
"""

import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

from hermes.rpc import messaging as msg
from hermes.rpc.server import Fail

_DEFAULT = "https://setup.hermes-agent.nousresearch.com"
_INVALID = "The Telegram setup service returned an incomplete response."
_EXPIRED = "This Telegram pairing expired. Start a new setup."


@dataclass(slots=True)
class _Pending:
    url: str
    revision: str
    expires: float
    poll: str = field(repr=False)
    bot: str = field(default="", repr=False)
    status: msg.TelegramStatus = field(default_factory=lambda: msg.TelegramStatus("waiting"))
    polling: bool = False


def _string(doc: dict[str, object], name: str) -> str:
    value = doc.get(name)
    return value.strip() if isinstance(value, str) else ""


def _request(url: str, poll: str = "") -> dict[str, object]:
    import httpx

    try:
        with httpx.Client(timeout=10.0, follow_redirects=False) as client:
            if poll:
                response = client.get(url, headers={"Authorization": f"Bearer {poll}"})
                if response.status_code in (404, 410):
                    return {"status": "expired"}
            else:
                response = client.post(url, json={"bot_name": "Hermes Agent"})
            response.raise_for_status()
            body = response.json()
    except (httpx.HTTPError, ValueError):
        raise Fail("internal", "Telegram setup is unavailable. Try again shortly.") from None
    if not isinstance(body, dict):
        raise Fail("internal", _INVALID)
    return body


def _qr(link: str) -> tuple[str, ...]:
    import qrcode

    code = qrcode.QRCode(border=4)
    code.add_data(link)
    return tuple("".join("1" if cell else "0" for cell in line) for line in code.get_matrix())


class TelegramSetup:
    def __init__(self, base: str | None) -> None:
        self._base = (base or _DEFAULT).strip().rstrip("/") + "/v1/telegram/pairings"
        self._pending: dict[str, _Pending] = {}
        self._lock = threading.Lock()

    def _prune(self) -> None:
        for key, entry in tuple(self._pending.items()):
            if entry.expires <= time.time():
                del self._pending[key]

    def start(self, revision: str) -> msg.TelegramInvitation:
        endpoint = urlsplit(self._base)
        if endpoint.scheme != "https" and not (endpoint.scheme == "http" and endpoint.hostname in
                                              {"127.0.0.1", "::1", "localhost"}):
            raise Fail("invalid_params", "Use HTTPS for the Telegram setup service.")
        body = _request(self._base)
        remote, token = _string(body, "pairing_id"), _string(body, "poll_token")
        link = _string(body, "deep_link")
        try:
            expires = datetime.fromisoformat(_string(body, "expires_at")).timestamp()
            parsed = urlsplit(link)
        except (ValueError, OverflowError):
            raise Fail("internal", _INVALID) from None
        if (not re.fullmatch(r"[a-zA-Z0-9_-]+", remote) or not re.fullmatch(r"[!-~]+", token)
                or parsed.scheme != "https" or parsed.netloc.lower() not in ("t.me", "telegram.me")
                or not parsed.path.strip("/") or not link.isprintable() or len(link.encode("utf-8")) > 1024):
            raise Fail("internal", _INVALID)
        if expires <= time.time():
            raise Fail("not_found", _EXPIRED)
        # The QR and the clickable target must agree. Render locally, without a third party.
        handle = secrets.token_urlsafe(24)
        invite = msg.TelegramInvitation(handle, link, _qr(link), expires, _string(body, "suggested_username"))
        with self._lock:
            self._prune()
            self._pending[handle] = _Pending(f"{self._base}/{remote}", revision, expires, token)
        return invite

    def cancel(self, handle: str) -> None:
        with self._lock:
            self._pending.pop(handle, None)

    def poll(self, handle: str) -> msg.TelegramStatus:
        with self._lock:
            self._prune()
            pending = self._pending.get(handle)
            if not pending:
                return msg.TelegramStatus("expired")
            if pending.polling or pending.bot:
                return pending.status
            pending.polling = True
        try:
            body = _request(pending.url, pending.poll)
            with self._lock:
                self._prune()
                state = _string(body, "status")
                if state in ("expired", "claimed") or self._pending.get(handle) is not pending:
                    self._pending.pop(handle, None)
                    return msg.TelegramStatus("expired")
                if state == "waiting":
                    return pending.status
                bot = _string(body, "token")
                if state != "ready" or not re.fullmatch(r"[0-9]+:[a-zA-Z0-9_-]{30,}", bot):
                    raise Fail("internal", _INVALID)
                owner = str(body.get("owner_user_id") or "").strip()
                pending.status = msg.TelegramStatus("ready", _string(body, "bot_username") or None,
                                                    owner if re.fullmatch("[0-9]+", owner) else None)
                pending.poll, pending.bot = "", bot
                return pending.status
        finally:
            with self._lock:
                pending.polling = False

    def apply(self, params: msg.TelegramApply, save: Callable[[msg.UpdateChannel], msg.MessagingChannel]
              ) -> msg.MessagingChannel:
        users = list(dict.fromkeys(raw.strip() for raw in params.allowed_users))
        if not users or not all(re.fullmatch("[0-9]+", user) for user in users):
            raise Fail("invalid_params", "Add at least one numeric Telegram user ID.")
        with self._lock:
            self._prune()
            pending = self._pending.get(params.pairing)
            if pending is None:
                raise Fail("not_found", _EXPIRED)
            if not pending.bot:
                raise Fail("conflict", "Finish creating the bot in Telegram first.")
            edits = (msg.ChannelEdit("TELEGRAM_BOT_TOKEN", pending.bot),
                     msg.ChannelEdit("TELEGRAM_ALLOWED_USERS", ",".join(users)))
            result = save(msg.UpdateChannel("telegram", pending.revision, edits=edits))
            del self._pending[params.pairing]
        if result.enabled:
            return result
        try:
            return save(msg.UpdateChannel("telegram", result.revision, enabled=True))
        except Fail as error:
            raise Fail(error.kind, "Telegram credentials saved. Enable Telegram before restarting.") from None
