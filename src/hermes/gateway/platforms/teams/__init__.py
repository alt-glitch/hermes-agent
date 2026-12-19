"""Microsoft Teams through the Bot Framework, on `main`'s SDK (microsoft-teams-apps, `sdk.py`): activities
posted to our webhook, replies through the connector.

Configured by `TEAMS_CLIENT_ID`, `TEAMS_CLIENT_SECRET` and `TEAMS_TENANT_ID` (the block's `client_id` /
`client_secret` / `tenant_id` win), `TEAMS_PORT` / `port` (3978), `TEAMS_HOST` / `host` (every interface),
`TEAMS_SERVICE_URL` / `service_url` (the connector for a conversation not seen since the start; only
Microsoft's hosts are accepted), `TEAMS_REQUIRE_MENTION` / `require_mention` (false), `TEAMS_HOME_CHANNEL`,
and the block's `botframework_url` / `login_url` (where the Bot Framework's signing keys and Azure AD
live: the SDK's cloud environment, moved for a sovereign cloud or a stand-in). Needs the `teams` extra.

In: `POST /api/messages` on the gateway's loop (`hermes.gateway.listener.server`); the SDK's route is
handed to us through its `HttpServerAdapter`. Each activity's bearer token is prechecked and then
verified by the SDK before it is read, translated (`inbound`) in the SDK's handlers, handed to the sink
and only then answered 200, so the Bot Framework redelivers what was not admitted and the ledger drops
what was. `GET /health` answers `ok`. At most four activities are handled at once (503 past that).

Out: `App.send` to the conversation, with the bot's token from msal (the SDK's token manager, cached by
msal until it nears expiry). The service URL is the one the conversation's last verified activity named.
Text is Markdown as written (Teams renders it); a reply to a numeric message id goes into that message's
thread (`<id>;messageid=<message>`), falling back to the conversation when Teams refuses the thread.
Files go as a data-URI attachment with the caption; buttons as an Adaptive Card whose `Action.Execute`
press comes back as an `invoke` we answer with the pressed label. 4,096 characters per message, as
`main`'s send cut them. No edits, deletes or reactions.
"""

import asyncio
import base64
import logging
import mimetypes
import re
import urllib.parse
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

import httpx
import jwt
import requests

from hermes.core.scalars import parse_int
from hermes.gateway.adapter import Command, Fatal, Listener, Sink
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.platforms.http_client import Lost, NotSent
from hermes.gateway.platforms.teams import sdk
from hermes.gateway.platforms.teams.inbound import Reading, message, press
from hermes.gateway.types import (
    AdapterCaps,
    Buttons,
    ChatRef,
    Decision,
    Identity,
    ImageLinks,
    MediaKind,
    MediaRef,
    OutApproval,
    Outbound,
    Outcome,
    OutImage,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
    Wait,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.teams")

APPROVAL_VERB = "hermes_approve"
_APPROVAL_STYLES: Final[dict[Decision, Literal["positive", "destructive"]]] = {Decision.ONCE: "positive",
                                                                               Decision.DENY: "destructive"}
CAPS = AdapterCaps(max_len=4096, typing=True, buttons=True, image_links=ImageLinks.NATIVE,
                   files=frozenset({MediaKind.IMAGE, MediaKind.VIDEO, MediaKind.VOICE, MediaKind.AUDIO,
                                    MediaKind.DOCUMENT}))
# platform.teams.approval.resolved_*: the card a press is answered with, under its words (`main`'s
# `_on_card_action`); the invoke is answered when the press arrives, before the gateway settles it (REASONS)
RESOLVED = {"once": "✅ Allowed (once)", "session": "✅ Allowed (session)", "always": "✅ Always allowed",
            "deny": "❌ Denied"}
EXPIRED = ("⌛ Approval expired — the command was not run (it already timed out or was resolved "
           "elsewhere).")   # platform.shared.approval_expired
PATH = sdk.PATH
DEFAULT_SERVICE = "https://smba.trafficmanager.net/teams/"
CONNECTOR_HOSTS = frozenset({"smba.trafficmanager.net", "smba.infra.gov.teams.microsoft.us"})
MAX_BODY = 1 << 20
MAX_PENDING = 4
_UNAUTHORIZED = Response.json(401, {"error": "Unauthorized"})
_DEFAULT_MIME = {MediaKind.IMAGE: "image/png", MediaKind.VIDEO: "video/mp4", MediaKind.VOICE: "audio/mpeg",
                 MediaKind.AUDIO: "audio/mpeg"}
_GONE = {"BotNotInConversationRoster", "ConversationNotFound", "ConversationBlocked"}
# `main`'s conversation-id charset (plus a channel thread's `;messageid=`): the SDK puts the id into the
# connector's path as it is, so nothing else may reach it.
_CONVERSATION = re.compile(r"[A-Za-z0-9:@\-_.;=]+")
_TRANSIENT_AAD = {"temporarily_unavailable", "server_error"}
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.ProxyError, httpx.UnsupportedProtocol)


def connector(url: str) -> bool:
    """Whether *url* is Microsoft's connector (the only host our bearer token may be sent to unasked)."""
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.port in (None, 443) and parts.hostname in CONNECTOR_HOSTS


class TeamsAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    caps = CAPS

    def __init__(self, app: sdk.App, bridge: sdk.Bridge, *, app_id: str, tenant: str, host: str, port: int,
                 service_url: str, require_mention: bool) -> None:
        self.app = app
        self.bridge = bridge
        self.guard = sdk.Guard()
        self.app_id, self.tenant = app_id, tenant
        self.host, self.port = host, port
        self.service_url = service_url
        self.reading = Reading(app_id, require_mention, self._ours)
        self._sink: Sink | None = None
        self._ready = False
        self._closed = asyncio.Event()
        self._pending = 0
        self._services: OrderedDict[str, str] = OrderedDict()   # conversation -> its verified serviceUrl
        self._sent: OrderedDict[str, None] = OrderedDict()      # our activity ids, for reply-to-bot
        self._cards: OrderedDict[str, OutApproval] = OrderedDict()   # approval cards sent, by their prompt

        @app.on_message
        async def on_message(ctx: sdk.ActivityContext[sdk.MessageActivity]) -> None:
            await self._on_message()

        @app.on_card_action
        async def on_card_action(ctx: sdk.ActivityContext[sdk.AdaptiveCardInvokeActivity]) -> Any:
            return await self._on_press()

    async def connect(self) -> Identity:
        self._closed.clear()
        if not self._ready:
            await self.app.initialize()   # registers the messaging route on the bridge, sets up the token check
            self.guard.install(self.app)
            self._ready = True
        # The bot's token, as the SDK's token manager gets it (msal's client for the tenant), read here
        # for Azure AD's reason when it refuses the app; msal caches it for the sends.
        credentials = self.app.credentials
        assert isinstance(credentials, sdk.ClientCredentials)   # `create` gives the SDK a client id and secret
        client = self.app._token_manager._get_confidential_client(credentials, self.tenant)
        try:
            answer = await asyncio.to_thread(client.acquire_token_for_client, [self.app.cloud.bot_scope])
        except (requests.RequestException, OSError, ValueError) as error:
            log.warning("teams: could not reach Azure AD (%s); listening anyway", error)
            return Identity(self.app_id, self.app_id)
        if not answer.get("access_token"):
            reason = str(answer.get("error_description") or answer.get("error") or answer).splitlines()[0]
            if answer.get("error") in _TRANSIENT_AAD:
                log.warning("teams: Azure AD could not issue a token (%s); listening anyway", reason)
            else:
                raise Fatal(f"Azure AD rejected the Teams app credentials ({reason}). Check TEAMS_CLIENT_ID, "
                            "TEAMS_CLIENT_SECRET and TEAMS_TENANT_ID.")
        return Identity(self.app_id, self.app_id)

    async def listen(self, sink: Sink) -> None:
        self._sink = sink

        async def handle(request: Request) -> Response:
            return await self._handle(request)

        server = await serve_on(self.listener, handle, self.host, self.port)
        log.info("[teams] Webhook server listening on %s:%d%s", self.host or "* (all interfaces, IPv4+IPv6)",
                 self.port, PATH)
        try:
            await self._closed.wait()
        finally:
            server.close()

    async def _handle(self, request: Request) -> Response:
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
            return await self._activity(request)
        finally:
            self._pending -= 1

    async def _activity(self, request: Request) -> Response:
        try:
            activity = request.json() if request.body else None
        except ValueError:
            return Response(400)
        if not isinstance(activity, dict):
            return Response(400)
        kind = str(activity.get("type"))[:32]
        authorization = request.headers.get("authorization", "")
        if (problem := sdk.precheck(authorization, self.app_id, self.app.cloud)) is not None:
            log.warning("teams: inbound activity rejected (type=%s): %s", kind, problem)
            return _UNAUTHORIZED
        current = sdk.Admission(activity)
        token = sdk.admission.set(current)
        try:
            answer = await self.bridge.handle(activity, authorization)
        finally:
            sdk.admission.reset(token)
        if current.wait:
            log.warning("teams: signing-key refresh budget spent; retry in %ds", current.wait)
            return Response(503, b"", (("Retry-After", str(current.wait)),))
        status = answer.get("status", 200)
        if status == 401:
            log.warning("teams: inbound activity rejected (type=%s): %s", kind, current.refused or "unauthorized")
            return _UNAUTHORIZED
        self._verified(activity)
        body = answer.get("body")
        return Response.json(status, body) if body is not None else Response(status)

    def _verified(self, activity: Mapping[str, Any]) -> None:
        """Remember the service URL a verified activity named for its conversation."""
        service = activity.get("serviceUrl")
        conversation = activity.get("conversation")
        if isinstance(service, str) and service and isinstance(conversation, dict) and conversation.get("id"):
            _remember(self._services, _base(str(conversation["id"])), service)

    def _posted(self) -> Mapping[str, Any]:
        current = sdk.admission.get()
        if current is None or self._sink is None:
            raise RuntimeError("a Teams activity outside the webhook")
        self._verified(current.activity)
        return current.activity

    async def _on_message(self) -> None:
        activity = self._posted()
        inbound = message(activity, self.reading, self.tenant)
        if inbound is not None and self._sink is not None:
            await self._sink(inbound)

    async def _on_press(self) -> Any:
        activity = self._posted()
        pressed = press(activity, self.reading, self.tenant)
        if pressed is None or self._sink is None:
            return None
        inbound, label = pressed
        await self._sink(inbound)
        kind, _, rest = inbound.text.partition(":")
        choice, _, prompt = rest.partition(":")
        drawn = self._cards.pop(prompt, None) if kind == "ea" else None
        if drawn is not None and choice in RESOLVED:   # `main`'s `_on_card_action`: the card, then the answer
            card = sdk.AdaptiveCard(version="1.4", body=[*_approval_body(drawn), sdk.TextBlock(
                text=RESOLVED[choice], wrap=True, weight="Bolder")])
        else:
            card = sdk.AdaptiveCard(version="1.4", body=[sdk.TextBlock(text=label or "✓", wrap=True, weight="Bolder")])
        return sdk.InvokeResponse(status=200, body=sdk.AdaptiveCardActionCardResponse(value=card))

    def _ours(self, activity_id: str) -> bool:
        return activity_id in self._sent

    # --- out -----------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return text

    async def send(self, out: Outbound) -> SendResult:
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            if out.native.resolved.decision is not None:
                return SendResult.ok(None)   # the press's own answer already redrew the card (`_on_press`)
            out = Outbound(out.target, EXPIRED)   # a late press: the card shows its choice, so the chat is told
        try:
            data = await asyncio.to_thread(Path(out.file.path).read_bytes) if out.file is not None else b""
        except OSError as error:
            return SendResult.refused(f"cannot read {out.file.path if out.file else 'the file'}: {error}")
        chat = out.target.chat.chat_id
        reply_to = out.target.reply_to
        if reply_to and reply_to.isdigit() and reply_to != "0":
            threaded = await self._post(f"{_base(chat)};messageid={reply_to}", self._activity_of(out, data))
            if threaded.outcome is not Outcome.REFUSED or threaded.retry_after is not None or threaded.gone:
                return threaded
            log.debug("teams: threaded reply refused (%s); sending to the conversation", threaded.error)
        return await self._post(chat, self._activity_of(out, data))

    def _activity_of(self, out: Outbound, data: bytes) -> sdk.MessageActivityInput:
        activity = sdk.MessageActivityInput()
        text = self.render(out.text) if out.text else None
        if out.file is not None:
            kind = mimetypes.guess_type(out.file.path)[0] or _DEFAULT_MIME.get(out.file.kind,
                                                                                "application/octet-stream")
            # A data URI with no name, as `main` attaches it (`_send_media_attachment`).
            activity.add_attachments(sdk.Attachment(content_type=kind,
                                                    content_url=f"data:{kind};base64,{base64.b64encode(data).decode()}"))
            if out.file.caption and not text:
                text = out.file.caption
        if isinstance(out.native, OutImage):   # by its URL, typed by its path as `main`'s `_send_media_attachment`
            kind = mimetypes.guess_type(out.native.url.split("?")[0])[0] or _DEFAULT_MIME[MediaKind.IMAGE]
            activity.add_attachments(sdk.Attachment(content_type=kind, content_url=out.native.url))
            text = text or out.native.alt or None
        if isinstance(out.native, OutApproval):
            activity.add_card(approval_card_of(out.native))
            text = None
            for choice in out.native.choices[:1]:   # every button names the card's prompt (`ea:<choice>:<prompt>`)
                _remember(self._cards, choice.button.data.rpartition(":")[2], out.native, keep=64)
        elif out.buttons:
            activity.add_card(_card(text or "", out.buttons))
            text = None
        if text:
            activity.text = text
        return activity

    async def _post(self, conversation: str, activity: sdk.MessageActivityInput | sdk.TypingActivityInput,
                    ) -> SendResult:
        if not _CONVERSATION.fullmatch(conversation):
            return SendResult.refused("not a Teams conversation id")
        try:
            sent: sdk.SentActivity = await self.app.send(conversation, activity,
                                                         service_url=self._service(conversation))
        except httpx.HTTPStatusError as error:
            return self._refused(error.response)
        except _NOT_SENT as error:
            return SendResult.refused(f"{type(error).__name__}: {error}")
        except httpx.TransportError as error:
            return SendResult.unknown(f"{type(error).__name__}: {error}")
        except requests.RequestException as error:   # msal could not reach Azure AD: nothing was posted
            return SendResult.refused(f"no Bot Framework token: {error}")
        except ValueError as error:   # the SDK's token manager: Azure AD answered without a token
            return SendResult.refused(f"Azure AD refused the Teams app a token: {error}")
        except jwt.PyJWTError as error:   # the SDK reads the bot token's claims before it posts
            return SendResult.refused(f"Azure AD's token is unreadable: {error}")
        except Exception as error:   # anything else the SDK raises: whether the post landed is not known
            log.warning("teams: send to %s failed", conversation, exc_info=True)
            return SendResult.unknown(f"{type(error).__name__}: {error}")
        if sent.id:
            _remember(self._sent, sent.id, None, keep=500)
        return SendResult.ok(sent.id or None)

    def _refused(self, response: httpx.Response) -> SendResult:
        try:
            parsed = response.json()
        except ValueError:
            parsed = None
        raw = parsed.get("error") if isinstance(parsed, dict) else None
        error: dict[str, Any] = raw if isinstance(raw, dict) else {}
        code = str(error.get("code") or "")
        detail = f"Teams {response.status_code} {code}: {error.get('message') or response.text[:200]}".strip()
        log.error("teams: send failed: %s", detail)
        wait = Wait.parse(response.headers.get("retry-after")) if response.status_code == 429 else None
        return SendResult.refused(detail, retry_after=wait, gone=code in _GONE)

    def _service(self, conversation: str) -> str:
        return (self._services.get(_base(conversation)) or self.service_url).rstrip("/")

    async def typing(self, chat: ChatRef) -> None:
        result = await self._post(chat.chat_id, sdk.TypingActivityInput())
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
        """A file's bytes over httpx (as `main` fetched them), the bot's token sent only to the connector."""
        headers = {"User-Agent": "Mozilla/5.0 (compatible; HermesAgent/1.0)"}
        if connector(media.ref):
            headers["Authorization"] = f"Bearer {await self.app.token_provider.get_app_token()}"
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client, \
                    client.stream("GET", media.ref, headers=headers) as response:
                if not response.is_success:
                    raise Lost(f"download failed: HTTP {response.status_code}")
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data += chunk
                    if len(data) > limit:
                        raise ValueError(f"the file is larger than {limit} bytes")
                return bytes(data)
        except _NOT_SENT as error:
            raise NotSent(f"{type(error).__name__}: {error}") from None
        except httpx.HTTPError as error:
            raise Lost(f"{type(error).__name__}: {error}") from None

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


def _card(text: str, buttons: Buttons) -> sdk.AdaptiveCard:
    """The message's text over its buttons; a press comes back as an invoke carrying `hermes_data`."""
    actions = [sdk.ExecuteAction(title=b.label, verb="hermes", data={"hermes_data": b.data, "hermes_label": b.label})
               for row in buttons for b in row]
    return sdk.AdaptiveCard(version="1.4", body=[sdk.TextBlock(text=text, wrap=True)], actions=actions or None)


def _approval_body(card: OutApproval) -> list[sdk.TextBlock]:
    """The card's words as `main`'s Teams drew them (`_approval_body`): the header in bold, the command in a
    code block, the reason in a subtle block."""
    return [sdk.TextBlock(text=f"⚠️ {card.header}", wrap=True, weight="Bolder"),
            sdk.TextBlock(text=f"```\n{card.command}\n```", wrap=True),
            sdk.TextBlock(text=f"{card.reason_label}: {card.reason}", wrap=True, is_subtle=True)]


def approval_card_of(card: OutApproval) -> sdk.AdaptiveCard:
    """The approval card as `main`'s Teams drew it (`_approval_body`): the header in bold, the command in a
    code block, the reason in a subtle block, the deadline line; its buttons with `main`'s labels, Allow Once
    positive and Deny destructive, verb `hermes_approve`. The command is shown whole: `main` cut it at 2000
    characters only after sending it whole just before the card, which the gateway does not do yet."""
    body = _approval_body(card)
    if card.deadline:
        body.append(sdk.TextBlock(text=card.deadline, wrap=True))
    actions = [sdk.ExecuteAction(title=c.button.label, verb=APPROVAL_VERB,
                                 data={"hermes_data": c.button.data, "hermes_label": c.button.label},
                                 style=_APPROVAL_STYLES.get(c.decision))
               for c in card.choices]
    return sdk.AdaptiveCard(version="1.4", body=body, actions=actions or None)


def _setting(settings: PlatformSettings, key: str, env: str) -> str:
    value = settings.extra.get(key)
    return str(value).strip() if value not in (None, "") else (settings.env(env) or "").strip()


def create(settings: PlatformSettings, home: Home) -> TeamsAdapter:
    client_id = _setting(settings, "client_id", "TEAMS_CLIENT_ID")
    secret = settings.secret(None, "client_secret") or settings.secret("TEAMS_CLIENT_SECRET")
    tenant = _setting(settings, "tenant_id", "TEAMS_TENANT_ID")
    if not (client_id and secret and tenant):
        raise Fatal("TEAMS_CLIENT_ID, TEAMS_CLIENT_SECRET, and TEAMS_TENANT_ID are all required")
    service = _setting(settings, "service_url", "TEAMS_SERVICE_URL") or DEFAULT_SERVICE
    if not connector(service):
        log.warning("teams: TEAMS_SERVICE_URL host is not on the Bot Framework allowlist; using %s", DEFAULT_SERVICE)
        service = DEFAULT_SERVICE
    bridge = sdk.Bridge()
    # Every option the SDK would otherwise read from the process environment (CLIENT_ID, CLOUD, SERVICE_URL,
    # DANGEROUSLY_ALLOW_UNAUTHENTICATED_REQUESTS) is given here, so only Hermes' settings decide them.
    app = sdk.App(client_id=client_id, client_secret=secret.reveal(), tenant_id=tenant, cloud=_cloud(settings),
                  service_url=service.rstrip("/"), http_server_adapter=bridge,
                  dangerously_allow_unauthenticated_requests=False,
                  client=sdk.ClientOptions(headers={"User-Agent": "Hermes"}, timeout=30.0))
    mention = settings.extra.get("require_mention", settings.env("TEAMS_REQUIRE_MENTION"))
    adapter = TeamsAdapter(app, bridge, app_id=client_id, tenant=tenant, host=_setting(settings, "host", "TEAMS_HOST"),
                           port=parse_int(_setting(settings, "port", "TEAMS_PORT"), 3978, lo=1, hi=65535),
                           service_url=service, require_mention=_mention(mention))
    adapter.listener = settings.listener
    return adapter


def _mention(value: object) -> bool:
    """`main`'s reading: unset is off, and any word but false/0/no/off is on."""
    if value is None or isinstance(value, bool):
        return bool(value)
    return str(value).strip().lower() not in {"false", "0", "no", "off"}


def _cloud(settings: PlatformSettings) -> sdk.CloudEnvironment:
    """The SDK's public cloud, with the Bot Framework's key set (`botframework_url`) and Azure AD
    (`login_url`) moved where the block says."""
    botframework = str(settings.extra.get("botframework_url") or "").strip().rstrip("/")
    login = str(settings.extra.get("login_url") or "").strip().rstrip("/")
    return sdk.with_overrides(
        sdk.PUBLIC, openid_metadata_url=f"{botframework}/v1/.well-known/openidconfiguration" if botframework else None,
        login_endpoint=login or None)
