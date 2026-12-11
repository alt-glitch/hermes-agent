"""Microsoft Teams through the Bot Framework: activities posted to our webhook, replies through the connector.

Configured by `TEAMS_CLIENT_ID`, `TEAMS_CLIENT_SECRET` and `TEAMS_TENANT_ID` (the block's `client_id` /
`client_secret` / `tenant_id` win), `TEAMS_PORT` / `port` (3978), `TEAMS_HOST` / `host` (every interface),
`TEAMS_SERVICE_URL` / `service_url` (the connector for a conversation not seen since the start; only
Microsoft's hosts are accepted), `TEAMS_REQUIRE_MENTION` / `require_mention` (false), `TEAMS_HOME_CHANNEL`,
and the block's `botframework_url` / `login_url` (Microsoft's sign-in services, moved for a stand-in).
Needs the `teams` extra (PyJWT, for RS256).

In: `POST /api/messages` on the gateway's loop (`hermes.gateway._http`), each activity's bearer token
verified (`_auth.Verifier`) before it is read, translated (`_inbound`), handed to the sink and only then
answered 200, so the Bot Framework redelivers what was not admitted and the ledger drops what was.
`GET /health` answers `ok`. At most four activities are handled at once (503 past that).

Out: `POST <serviceUrl>/v3/conversations/<id>/activities` with a client-credentials token (`_auth.Tokens`).
The service URL is the one the conversation's last verified activity named. Text is Markdown as written
(Teams renders it); a reply to a numeric message id goes into that message's thread
(`<id>;messageid=<message>`), falling back to the conversation when Teams refuses the thread. Files go as
a data-URI attachment with the caption; buttons as an Adaptive Card whose `Action.Execute` press comes
back as an `invoke` we answer with the pressed label. 4,096 characters per message, as `main`'s send cut
them. No edits, deletes or reactions.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import urllib.parse
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_int
from hermes.gateway._http import Request, Response, serve_on
from hermes.gateway.adapter import Command, Fatal, Listener, Sink
from hermes.gateway.platforms._web import Lost, NotSent, Reply, Web
from hermes.gateway.platforms.teams._inbound import Reading, message, press
from hermes.gateway.types import (
    AdapterCaps,
    Buttons,
    ChatRef,
    Identity,
    MediaKind,
    MediaRef,
    Outbound,
    Outcome,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings
    from hermes.gateway.platforms.teams._auth import Endpoints, Tokens, Verifier

log = logging.getLogger("hermes.gateway.platforms.teams")

CAPS = AdapterCaps(max_len=4096, typing=True, buttons=True,
                   files=frozenset({MediaKind.IMAGE, MediaKind.VIDEO, MediaKind.VOICE, MediaKind.AUDIO,
                                    MediaKind.DOCUMENT}))
PATH = "/api/messages"
DEFAULT_SERVICE = "https://smba.trafficmanager.net/teams/"
CONNECTOR_HOSTS = frozenset({"smba.trafficmanager.net", "smba.infra.gov.teams.microsoft.us"})
MAX_BODY = 1 << 20
MAX_PENDING = 4
_UNAUTHORIZED = Response.json(401, {"error": "Unauthorized"})
_DEFAULT_MIME = {MediaKind.IMAGE: "image/png", MediaKind.VIDEO: "video/mp4", MediaKind.VOICE: "audio/mpeg",
                 MediaKind.AUDIO: "audio/mpeg"}
_GONE = {"BotNotInConversationRoster", "ConversationNotFound", "ConversationBlocked"}


def connector(url: str) -> bool:
    """Whether *url* is Microsoft's connector (the only host our bearer token may be sent to unasked)."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.port in (None, 443) and parts.hostname in CONNECTOR_HOSTS


class TeamsAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    caps = CAPS

    def __init__(self, web: Web, verifier: Verifier, tokens: Tokens, *, app_id: str, tenant: str, host: str,
                 port: int, service_url: str, require_mention: bool) -> None:
        self.web = web
        self.verifier = verifier
        self.tokens = tokens
        self.app_id, self.tenant = app_id, tenant
        self.host, self.port = host, port
        self.service_url = service_url
        self.reading = Reading(app_id, require_mention, self._ours)
        self._closed = asyncio.Event()
        self._pending = 0
        self._services: OrderedDict[str, str] = OrderedDict()   # conversation -> its verified serviceUrl
        self._sent: OrderedDict[str, None] = OrderedDict()      # our activity ids, for reply-to-bot

    async def connect(self) -> Identity:
        from hermes.gateway.platforms.teams._auth import Rejected

        self._closed.clear()
        try:
            await self.tokens.get()
        except Rejected as error:
            raise Fatal(f"Azure AD rejected the Teams app credentials ({error}). Check TEAMS_CLIENT_ID, "
                        "TEAMS_CLIENT_SECRET and TEAMS_TENANT_ID.") from None
        except (NotSent, Lost, OSError) as error:
            log.warning("teams: could not reach Azure AD (%s); listening anyway", error)
        return Identity(self.app_id, self.app_id)

    async def listen(self, sink: Sink) -> None:
        async def handle(request: Request) -> Response:
            return await self._handle(request, sink)

        server = await serve_on(self.listener, handle, self.host, self.port)
        log.info("[teams] Webhook server listening on %s:%d%s", self.host or "* (all interfaces, IPv4+IPv6)",
                 self.port, PATH)
        try:
            await self._closed.wait()
        finally:
            server.close()

    async def _handle(self, request: Request, sink: Sink) -> Response:
        if request.method == "GET" and request.path == "/health":
            return Response(200, b"ok", (("Content-Type", "text/plain; charset=utf-8"),))
        if request.path != PATH:
            return Response(404)
        if request.method != "POST":
            return Response(405)
        if len(request.body) > MAX_BODY:
            return Response(413)
        if self._pending >= MAX_PENDING:
            return Response(503, b"", (("Retry-After", "1"),))
        self._pending += 1
        try:
            return await self._activity(request, sink)
        finally:
            self._pending -= 1

    async def _activity(self, request: Request, sink: Sink) -> Response:
        from hermes.gateway.platforms.teams._auth import Busy, Unauthorized

        try:
            activity = json.loads(request.body or b"null")
        except ValueError:
            return Response(400)
        if not isinstance(activity, dict):
            return Response(400)
        service = activity.get("serviceUrl") if isinstance(activity.get("serviceUrl"), str) else None
        try:
            await self.verifier.verify(request.headers.get("authorization", ""), service)
        except Busy as busy:
            log.warning("teams: %s", busy)
            return Response(503, b"", (("Retry-After", str(busy.seconds)),))
        except Unauthorized as error:
            log.warning("teams: inbound activity rejected (type=%s): %s", str(activity.get("type"))[:32], error)
            return _UNAUTHORIZED
        conversation = activity.get("conversation") if isinstance(activity.get("conversation"), dict) else {}
        if service and conversation.get("id"):
            _remember(self._services, _base(str(conversation["id"])), service)
        if (pressed := press(activity, self.reading, self.tenant)) is not None:
            inbound, label = pressed
            await sink(inbound)
            return Response.json(200, {"statusCode": 200, "type": "application/vnd.microsoft.card.adaptive",
                                       "value": _card([{"type": "TextBlock", "text": label or "✓", "wrap": True,
                                                        "weight": "Bolder"}], ())})
        inbound = message(activity, self.reading, self.tenant)
        if inbound is not None:
            await sink(inbound)
        return Response(200)

    def _ours(self, activity_id: str) -> bool:
        return activity_id in self._sent

    # --- out -----------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        try:
            activity = await asyncio.to_thread(self._activity_of, out)
        except OSError as error:
            return SendResult.refused(f"cannot read {out.file.path if out.file else 'the file'}: {error}")
        chat = out.target.chat.chat_id
        reply_to = out.target.reply_to
        if reply_to and reply_to.isdigit() and reply_to != "0":
            threaded = await self._post(f"{_base(chat)};messageid={reply_to}", activity)
            if threaded.outcome is not Outcome.REFUSED or threaded.retry_after is not None or threaded.gone:
                return threaded
            log.debug("teams: threaded reply refused (%s); sending to the conversation", threaded.error)
        return await self._post(chat, activity)

    def _activity_of(self, out: Outbound) -> dict[str, Any]:
        activity: dict[str, Any] = {"type": "message"}
        if out.text:
            activity["text"] = self.render(out.text)
        if out.file is not None:
            kind = mimetypes.guess_type(out.file.path)[0] or _DEFAULT_MIME.get(out.file.kind,
                                                                                "application/octet-stream")
            data = base64.b64encode(Path(out.file.path).read_bytes()).decode()
            activity["attachments"] = [{"contentType": kind, "contentUrl": f"data:{kind};base64,{data}",
                                        "name": Path(out.file.path).name}]
            if out.file.caption and not out.text:
                activity["text"] = out.file.caption
        if out.buttons:
            body = [{"type": "TextBlock", "text": activity.pop("text", ""), "wrap": True}]
            activity["attachments"] = [*activity.get("attachments", ()),
                                       {"contentType": "application/vnd.microsoft.card.adaptive",
                                        "content": _card(body, out.buttons)}]
        return activity

    async def _post(self, conversation: str, activity: Mapping[str, Any]) -> SendResult:
        from hermes.gateway.platforms.teams._auth import Rejected

        try:
            token = await self.tokens.get()
        except Rejected as error:
            return SendResult.refused(f"Azure AD rejected the Teams app credentials: {error}")
        except (NotSent, Lost, OSError) as error:
            return SendResult.refused(f"no Bot Framework token: {error}")
        payload = {**activity, "from": {"id": self.app_id}, "conversation": {"id": conversation}}
        path = urllib.parse.quote(conversation, safe=":@;=")
        url = f"{self._service(conversation)}v3/conversations/{path}/activities"
        try:
            reply = await self.web.request("POST", url, json_body=payload, headers={"Authorization": f"Bearer {token}"})
        except NotSent as error:
            return SendResult.refused(str(error))
        except Lost as error:
            return SendResult.unknown(str(error))
        return self._result(reply)

    def _result(self, reply: Reply) -> SendResult:
        parsed = reply.json()
        body: dict[str, Any] = parsed if isinstance(parsed, dict) else {}
        if reply.ok:
            sent = str(body.get("id") or "") or None
            if sent:
                _remember(self._sent, sent, None, keep=500)
            return SendResult.ok(sent)
        if reply.status == 401:
            self.tokens.forget()
        raw = body.get("error")
        error: dict[str, Any] = raw if isinstance(raw, dict) else {}
        code = str(error.get("code") or "")
        detail = f"Teams {reply.status} {code}: {error.get('message') or reply.text[:200]}".strip()
        log.error("teams: send failed: %s", detail)
        return reply.refused(detail, gone=code in _GONE)

    def _service(self, conversation: str) -> str:
        found = self._services.get(_base(conversation)) or self.service_url
        return found if found.endswith("/") else found + "/"

    async def typing(self, chat: ChatRef) -> None:
        result = await self._post(chat.chat_id, {"type": "typing"})
        if result.outcome is not Outcome.OK:
            log.debug("teams: typing failed: %s", result.error)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Teams has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("Teams messages are not edited here")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        headers = {"User-Agent": "Mozilla/5.0 (compatible; HermesAgent/1.0)"}
        if connector(media.ref):
            headers["Authorization"] = f"Bearer {await self.tokens.get()}"
        return await self.web.download(media.ref, limit, headers=headers)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()


def _base(conversation: str) -> str:
    return conversation.split(";", 1)[0]


def _remember[V](table: OrderedDict[str, V], key: str, value: V, *, keep: int = 1000) -> None:
    table[key] = value
    table.move_to_end(key)
    while len(table) > keep:
        table.popitem(last=False)


def _card(body: list[dict[str, Any]], buttons: Buttons) -> dict[str, Any]:
    actions = [{"type": "Action.Execute", "title": b.label, "verb": "hermes",
                "data": {"hermes_data": b.data, "hermes_label": b.label}} for row in buttons for b in row]
    card: dict[str, Any] = {"type": "AdaptiveCard", "version": "1.4", "body": body}
    if actions:
        card["actions"] = actions
    return card


def _setting(settings: PlatformSettings, key: str, env: str) -> str:
    value = settings.extra.get(key)
    return str(value).strip() if value not in (None, "") else (settings.env(env) or "").strip()


def create(settings: PlatformSettings, home: Home) -> TeamsAdapter:
    try:
        from hermes.gateway.platforms.teams._auth import Endpoints, Tokens, Verifier
    except ModuleNotFoundError as error:
        raise Fatal("Microsoft Teams needs the 'teams' extra: hermes pm install --extra teams") from error
    client_id = _setting(settings, "client_id", "TEAMS_CLIENT_ID")
    secret = settings.secret(None, "client_secret") or settings.secret("TEAMS_CLIENT_SECRET")
    tenant = _setting(settings, "tenant_id", "TEAMS_TENANT_ID")
    if not (client_id and secret and tenant):
        raise Fatal("TEAMS_CLIENT_ID, TEAMS_CLIENT_SECRET, and TEAMS_TENANT_ID are all required")
    service = _setting(settings, "service_url", "TEAMS_SERVICE_URL") or DEFAULT_SERVICE
    if not connector(service):
        log.warning("teams: TEAMS_SERVICE_URL host is not on the Bot Framework allowlist; using %s", DEFAULT_SERVICE)
        service = DEFAULT_SERVICE
    endpoints = _endpoints(settings, Endpoints)
    web = Web(timeout=30.0)
    mention = settings.extra.get("require_mention", settings.env("TEAMS_REQUIRE_MENTION"))
    adapter = TeamsAdapter(web, Verifier(web, client_id, endpoints), Tokens(web, endpoints, tenant, client_id, secret),
                        app_id=client_id, tenant=tenant, host=_setting(settings, "host", "TEAMS_HOST"),
                        port=parse_int(_setting(settings, "port", "TEAMS_PORT"), 3978, lo=1, hi=65535),
                        service_url=service, require_mention=_mention(mention))
    adapter.listener = settings.listener
    return adapter


def _mention(value: object) -> bool:
    """`main`'s reading: unset is off, and any word but false/0/no/off is on."""
    if value is None or isinstance(value, bool):
        return bool(value)
    return str(value).strip().lower() not in {"false", "0", "no", "off"}


def _endpoints(settings: PlatformSettings, kind: type[Endpoints]) -> Endpoints:
    defaults = kind()
    return kind(botframework=str(settings.extra.get("botframework_url") or defaults.botframework).rstrip("/"),
                login=str(settings.extra.get("login_url") or defaults.login).rstrip("/"))
