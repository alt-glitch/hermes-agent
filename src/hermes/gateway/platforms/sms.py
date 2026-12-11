"""SMS through Twilio: inbound by Twilio's webhook, replies by its REST API, with the standard library.

Configured by `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` and `TWILIO_PHONE_NUMBER` (the number replies
come from, E.164), with `SMS_WEBHOOK_HOST` (127.0.0.1) and `SMS_WEBHOOK_PORT` (8080) where the webhook
listens, `SMS_WEBHOOK_URL` (the public URL set in the Twilio console, required: Twilio signs it), or
`SMS_INSECURE_NO_SIGNATURE=true` to accept unsigned posts (development only), and `SMS_HOME_CHANNEL`.

In: `POST /webhooks/twilio` with Twilio's form (`From`, `To`, `Body`, `MessageSid`), checked against
`X-Twilio-Signature` (HMAC-SHA1 of the URL and the sorted fields; Twilio may sign the URL with or
without its scheme's default port, so both are tried). Each number is one DM; the message id is the
`MessageSid`, so a post Twilio retries is answered once. Posts from our own number and posts with no
text are answered with empty TwiML and dropped. The answer (empty TwiML) goes back once the gateway
admitted the message. Out: `Messages.json` with `From`/`To`/`Body`, Markdown stripped (a phone
shows it literally), 1,600 characters per message (about ten segments).
"""

import asyncio
import base64
import hashlib
import hmac
import logging
import time
import urllib.parse
from collections.abc import Sequence
from typing import TYPE_CHECKING

from hermes.core.scalars import parse_bool, parse_int
from hermes.core.secret import Secret
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.adapter import Command, Fatal, Listener, Sink
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.platforms.http_client import Reply, Web, write
from hermes.gateway.platforms.plain_text import strip_markdown
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    Inbound,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.sms")

CAPS = AdapterCaps(max_len=1600)
PATH = "/webhooks/twilio"
_BODY_CAP = 64 * 1024
_TWIML = b'<?xml version="1.0" encoding="UTF-8"?><Response></Response>'
# Twilio error codes that mean this number can never be written again (opted out with STOP,
# unreachable, not a mobile number).
_GONE = {21610, 21612, 21614}


def _redact(number: str) -> str:
    """A number as logs show it: country code and last digits only."""
    if len(number) <= 4:
        return "****"
    return number[:2] + "****" + number[-2:] if len(number) <= 8 else number[:4] + "****" + number[-4:]


class SmsAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    caps = CAPS

    def __init__(self, web: Web, account: str, number: str, *, host: str, port: int, url: str | None,
                 token: Secret | None) -> None:
        self.web = web
        self.account = account
        self.number = number
        self.host, self.port, self.url = host, port, url
        self.token = token
        self._closed = asyncio.Event()

    async def connect(self) -> Identity:
        self._closed.clear()
        return Identity(self.number, self.number)

    async def listen(self, sink: Sink) -> None:
        async def handle(request: Request) -> Response:
            return await self._post(request, sink)

        server = await serve_on(self.listener, handle, self.host, self.port)
        log.info("sms: Twilio webhook listening on %s:%d, from %s", self.host, self.port, _redact(self.number))
        try:
            await self._closed.wait()
        finally:
            server.close()

    async def _post(self, request: Request, sink: Sink) -> Response:
        if request.method == "GET" and request.path == "/health":
            return Response(200, b"ok")
        if request.method != "POST" or request.path != PATH:
            return Response(404)
        if len(request.body) > _BODY_CAP:
            return _twiml(413)
        try:
            form = urllib.parse.parse_qs(request.body.decode("utf-8"), keep_blank_values=True)
        except UnicodeDecodeError:
            return _twiml(400)
        if self.url:
            fields = {key: values[0] for key, values in form.items() if values}
            signature = request.headers.get("x-twilio-signature", "")
            if not signature or not self._signed(self.url, fields, signature):
                log.warning("sms: rejected: %s", "invalid Twilio signature" if signature else
                            "missing X-Twilio-Signature header")
                return _twiml(403)
        sender, text, sid = (form.get(key, [""])[0].strip() for key in ("From", "Body", "MessageSid"))
        if not sender or not text or sender == self.number:
            return _twiml(200)
        await sink(Inbound(chat=ChatRef("sms", ids.chat_id(sender), ChatType.DM, name=sender),
                           sender=Sender(ids.user_id(sender), sender), message_id=ids.platform_message_id(sid),
                           text=text, at=time.time()))
        return _twiml(200)

    def _signed(self, url: str, fields: dict[str, str], signature: str) -> bool:
        return any(self._matches(candidate, fields, signature) for candidate in _url_variants(url))

    def _matches(self, url: str, fields: dict[str, str], signature: str) -> bool:
        if not self.token:   # an empty key is public: never verify against it
            return False
        signed = url + "".join(key + fields[key] for key in sorted(fields))
        mac = hmac.new(self.token.reveal().encode(), signed.encode(), hashlib.sha1)
        digest = base64.b64encode(mac.digest()).decode()
        return hmac.compare_digest(digest.encode(), signature.encode())

    # --- out ---------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return strip_markdown(text)

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return SendResult.refused("SMS carries text only")
        answer = await write(self.web.request("POST", f"/{self.account}/Messages.json", form={
            "From": self.number, "To": out.target.chat.chat_id, "Body": strip_markdown(out.text)}))
        if not isinstance(answer, Reply):
            return answer
        parsed = answer.json()
        body = parsed if isinstance(parsed, dict) else {}
        if not answer.ok:
            message = str(body.get("message") or answer.text[:200])
            log.error("sms: send to %s failed: %s %s", _redact(out.target.chat.chat_id), answer.status, message)
            return answer.refused(f"Twilio {answer.status}: {message}", gone=body.get("code") in _GONE)
        return SendResult.ok(str(body.get("sid") or "") or None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("SMS has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("an SMS cannot be edited")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        return None

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        raise LookupError("SMS messages carry no files here")

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()


def _twiml(status: int) -> Response:
    return Response(status, _TWIML, (("Content-Type", "application/xml"),))


def _url_variants(url: str) -> list[str]:
    """The URL as configured, and with its scheme's default port added or removed."""
    parts = urllib.parse.urlsplit(url)
    default = {"https": 443, "http": 80}.get(parts.scheme)
    variants = [url]
    if default is not None and parts.hostname:
        if parts.port == default:
            variants.append(urllib.parse.urlunsplit(parts._replace(netloc=parts.hostname)))
        elif parts.port is None:
            variants.append(urllib.parse.urlunsplit(parts._replace(netloc=f"{parts.hostname}:{default}")))
    return variants


def create(settings: PlatformSettings, home: Home) -> SmsAdapter:
    account = settings.env("TWILIO_ACCOUNT_SID") or ""
    token = settings.secret("TWILIO_AUTH_TOKEN") or settings.api_key
    number = settings.env("TWILIO_PHONE_NUMBER") or ""
    url = (settings.env("SMS_WEBHOOK_URL") or "").strip() or None
    insecure = parse_bool(settings.env("SMS_INSECURE_NO_SIGNATURE"), default=False)
    port = parse_int(settings.env("SMS_WEBHOOK_PORT"), 8080, lo=0, hi=65535)
    if not number:
        raise Fatal("TWILIO_PHONE_NUMBER not set — cannot send replies")
    if not url and not insecure:
        raise Fatal("Refusing to start: SMS_WEBHOOK_URL is required for Twilio signature validation. Set it to the "
                    "public URL configured in your Twilio console (e.g. https://example.com/webhooks/twilio). For "
                    "local development without validation, set SMS_INSECURE_NO_SIGNATURE=true (NOT recommended "
                    "for production).")
    if insecure and not url:
        log.warning("sms: SMS_INSECURE_NO_SIGNATURE=true — Twilio signature validation is DISABLED. Any client that "
                    "can reach port %d can inject messages. Do NOT use this in production.", port)
    base = str(settings.extra.get("base_url") or "https://api.twilio.com/2010-04-01/Accounts")
    basic = base64.b64encode(f"{account}:{token.reveal() if token else ''}".encode()).decode()
    web = Web(base, headers={"Authorization": f"Basic {basic}"}, timeout=30.0)
    adapter = SmsAdapter(web, account, number, host=settings.env("SMS_WEBHOOK_HOST") or "127.0.0.1", port=port,
                      url=url, token=token)
    adapter.listener = settings.listener
    return adapter
