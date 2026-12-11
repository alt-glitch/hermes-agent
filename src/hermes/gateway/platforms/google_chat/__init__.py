"""Google Chat: events pulled from a Cloud Pub/Sub subscription or pushed over HTTP, replies through
the Chat REST API.

Configured as on `main`: `GOOGLE_CHAT_SUBSCRIPTION_NAME` (or `GOOGLE_CHAT_SUBSCRIPTION`;
`projects/<project>/subscriptions/<sub>`), `GOOGLE_CHAT_PROJECT_ID` (or `GOOGLE_CLOUD_PROJECT`; must
match the subscription's), `GOOGLE_CHAT_SERVICE_ACCOUNT_JSON` (a path or inline JSON; else
`GOOGLE_APPLICATION_CREDENTIALS`; else Application Default Credentials), `GOOGLE_CHAT_MAX_MESSAGES` (1),
`GOOGLE_CHAT_HOME_CHANNEL`, `GOOGLE_CHAT_ALLOWED_USERS` (emails); the block's `project_id`,
`subscription_name`, `service_account_json`, `max_messages` win, and `typing_status_text` names the
working marker. HTTP push: `GOOGLE_CHAT_HTTP_EVENTS_URL` (the public URL Chat posts to; alone it is
HTTP-only mode), `GOOGLE_CHAT_HTTP_EVENTS_AUDIENCE` (the token audience; else the URL) and
`GOOGLE_CHAT_HTTP_EVENTS_SERVICE_ACCOUNT_EMAIL` (comma-separated: whose tokens are accepted), or the
block's `http_events_url`, `http_events_audience`, `http_events_service_account_email`. The block's
`chat_url` / `pubsub_url` / `certs_url` / `token_url` move Google's APIs, its signing certificates and
the token endpoint users' tokens are refreshed at to a stand-in.

In (Pub/Sub): `projects/*/subscriptions/*:pull` over HTTPS, one message at a time by default; each is
decoded (`inbound`), handed to the sink, and only then acknowledged, so Pub/Sub redelivers what was not
admitted and the ledger drops what was. Chat sends a space's messages to an app only when it is
mentioned (Google strips the mention into `argumentText`), so every message is addressed.

In (HTTP push): `POST /api/platforms/google_chat/events` on the gateway's one listener (the API
server's port; `/p/<profile>/...` for a named profile), as `main`'s API server routed it. Its bearer
token is checked (`id_token`), the event decoded as a Pub/Sub one and handed to the sink before the
answer, so Chat's retry of an unanswered push reaches the ledger, which drops a repeat. The route is
mounted whenever the adapter runs (`main` answered it for any connected Google Chat adapter: without
the push settings it refuses as not configured).

Out: `POST v1/<space>/messages` with Chat's markup (`markup`), into the conversation's thread. Chat has
no typing indicator: the first `typing` of a turn posts a "Hermes is thinking…" message and the first
reply replaces its text, as `main` did, so no "message deleted" mark is left. Edits patch the text;
deletes delete. 4,000 characters per message. Files go up as the user who asked (Chat refuses service
accounts there), with the OAuth token `main`'s `/setup-files` stored; without one the chat is told how
to enable it. Inbound files are fetched with the bot's token from Chat's media endpoint.
"""

import asyncio
import base64
import binascii
import contextlib
import io
import json
import logging
import re
import time
import urllib.parse
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

import googleapiclient.http

from hermes.core.fs import read_json, write_json
from hermes.core.scalars import parse_int
from hermes.core.secret import Secret
from hermes.gateway.adapter import Bound, Command, Fatal, Listener, Sink
from hermes.gateway.listener.server import Request, Response
from hermes.gateway.platforms.google_chat.auth import (
    Credentials,
    Rejected,
    Tokens,
    Unusable,
    UserTokens,
    bot_credentials,
)
from hermes.gateway.platforms.google_chat.chat import (
    CHAT,
    TIMEOUT,
    UPLOAD_TIMEOUT,
    Answer,
    Chat,
    ChatRequest,
    Make,
    download_uri,
)
from hermes.gateway.platforms.google_chat.id_token import CERTS, CertsRequest, Verifier
from hermes.gateway.platforms.google_chat.inbound import (
    PLATFORM,
    Joined,
    Message,
    ThreadCounts,
    event_of,
    stamp,
    translate,
)
from hermes.gateway.platforms.google_chat.markup import render
from hermes.gateway.platforms.http_client import Lost, NotSent, Web
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    MediaKind,
    MediaRef,
    Outbound,
    Outcome,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
    Wait,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.google_chat")

CAPS = AdapterCaps(max_len=4000, edit=True, delete=True, typing=True, threads=True,
                   files=frozenset({MediaKind.IMAGE, MediaKind.VOICE, MediaKind.AUDIO, MediaKind.VIDEO,
                                    MediaKind.DOCUMENT}))
PUBSUB = "https://pubsub.googleapis.com"
THINKING = "Hermes is thinking…"
RETRY = Wait(1.0)   # Chat names no wait on a 429 or 5xx; `main` backed off 1 s, then 2 s
POLL = 60.0
_SUBSCRIPTION = re.compile(r"projects/(?P<project>[^/]+)/subscriptions/[^/]+")
_THREADED = "REPLY_MESSAGE_FALLBACK_TO_NEW_THREAD"
_RETRYABLE = frozenset({429, 500, 502, 503, 504})
_GOOGLE_HOSTS = ("googleapis.com", "chat.google.com", "drive.google.com", "docs.google.com",
                 "lh3.googleusercontent.com", "lh4.googleusercontent.com", "lh5.googleusercontent.com",
                 "lh6.googleusercontent.com")
_UPLOAD_MIME = {MediaKind.IMAGE: "image/*", MediaKind.VOICE: "audio/ogg", MediaKind.AUDIO: "audio/ogg",
                MediaKind.VIDEO: "video/mp4"}
_NO_OAUTH = "google_chat: native attachment requires user OAuth — run /setup-files in chat"

type Key = tuple[str, str | None]


class GoogleChatAdapter:
    caps = CAPS

    def __init__(self, web: Web, chat: Chat, tokens: Tokens, users: UserTokens, counts: ThreadCounts, *,
                 home: Path, subscription: str, pubsub_url: str, max_messages: int, thinking: str,
                 verifier: Verifier, listener: Listener | None = None) -> None:
        self.web, self.chat, self.tokens, self.users, self.counts = web, chat, tokens, users, counts
        self.home = home
        self.subscription = subscription   # "": HTTP push only
        self.pubsub_url = pubsub_url
        self.max_messages = max_messages
        self.thinking = thinking
        self.verifier, self.listener = verifier, listener
        self.bot: str | None = None
        self._closed = asyncio.Event()
        self._route: Bound | None = None
        self._sink: Sink | None = None                 # set while listening: pushes are admitted only then
        self._senders: dict[str, str] = {}             # space -> its latest sender's email (whose token uploads)
        self._markers: dict[Key, str] = {}             # (space, thread) -> the "thinking" message to replace
        self._posting: dict[Key, asyncio.Task[None]] = {}
        self._answered: set[Key] = set()               # a reply took the marker; none again until the next message

    # --- connection ----------------------------------------------------------------------------

    async def connect(self) -> Identity:
        self._closed.clear()
        await self._token()
        await asyncio.to_thread(self.counts.load)
        if self.subscription:
            await self._check_subscription()
        cached = read_json(self.home / "google_chat_bot_id.json")
        if isinstance(cached, dict) and cached.get("bot_user_id"):
            self.bot = str(cached["bot_user_id"])
        if self.listener is not None and self._route is None:
            self._route = self.listener.route(self._push)
        log.info("[GoogleChat] Connected; project=%s, inbound=%s, subscription=%s, bot_user_id=%s, "
                 "flow_control(msgs=%d)", self.subscription.split("/")[1] if self.subscription else "<unset>",
                 "pubsub" if self.subscription else "http", "<redacted>" if self.subscription else "<none>",
                 self.bot or "<unresolved>", self.max_messages)
        return Identity(self.subscription or self.verifier.audience, self.bot or self.tokens.email)

    async def _check_subscription(self) -> None:
        reply = await self.web.request("GET", f"{self.pubsub_url}/v1/{self.subscription}",
                                       headers=await self._auth(), timeout=20.0)
        if reply.status in (403, 404):
            raise Fatal("Pub/Sub subscription not found at configured path" if reply.status == 404 else
                        "Service Account lacks roles/pubsub.subscriber on the subscription")
        if not reply.ok:
            if reply.status == 401:
                self.tokens.forget()
            raise OSError(f"subscription check failed: HTTP {reply.status}")

    async def _token(self) -> Secret:
        """The bot's token; a credential Google refused or that cannot be built is `Fatal`."""
        try:
            return await self.tokens.get()
        except Rejected as error:
            raise Fatal(f"Google rejected the Google Chat credentials ({error}). Check "
                        "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON.") from None
        except Unusable as error:
            raise Fatal(str(error)) from None

    async def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {(await self._token()).reveal()}"}

    async def listen(self, sink: Sink) -> None:
        self._sink = sink
        try:
            if self.subscription:
                await self._pull_until_closed(sink)
            else:
                await self._closed.wait()
        finally:
            self._sink = None

    async def _pull_until_closed(self, sink: Sink) -> None:
        while not self._closed.is_set():
            began = time.monotonic()
            pull = asyncio.ensure_future(self._pull())
            closed = asyncio.ensure_future(self._closed.wait())
            done, _ = await asyncio.wait({pull, closed}, return_when=asyncio.FIRST_COMPLETED)
            if closed in done:
                pull.cancel()
                return
            closed.cancel()
            received = pull.result()
            for item in received:
                await self._receive(item, sink)
            if not received and time.monotonic() - began < 1.0:   # a server that does not hold the poll
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._closed.wait(), 1.0)

    async def _pull(self) -> list[dict[str, Any]]:
        url = f"{self.pubsub_url}/v1/{self.subscription}:pull"
        try:
            reply = await self.web.request("POST", url, json_body={"maxMessages": self.max_messages},
                                           headers=await self._auth(), timeout=POLL)
        except Lost:
            return []   # a long poll that outlived its wait; anything it leased comes back after the deadline
        if reply.status == 401:
            self.tokens.forget()
        if reply.status in (403, 404):
            raise Fatal("Service Account lacks pubsub.subscriber on the subscription" if reply.status == 403 else
                        "Pub/Sub subscription not found at configured path")
        if not reply.ok:
            raise OSError(f"Pub/Sub pull failed: HTTP {reply.status}")
        body = reply.json()
        found = body.get("receivedMessages") if isinstance(body, dict) else None
        return [item for item in found or () if isinstance(item, dict)]

    async def _receive(self, received: Mapping[str, Any], sink: Sink) -> None:
        message: Mapping[str, Any] = _object(received.get("message"))
        attributes = _object(message.get("attributes"))
        try:
            envelope = json.loads(base64.b64decode(str(message.get("data") or "")))
        except (ValueError, binascii.Error):
            envelope = None
        if not isinstance(envelope, dict):
            log.warning("google_chat: dropped a Pub/Sub message that is not a JSON object")
        else:
            event = event_of(envelope, str(attributes.get("ce-type") or ""))
            if isinstance(event, Joined):
                await self._joined(event)
            elif isinstance(event, Message):
                await self._admit(event, stamp(message.get("publishTime"), time.time()),
                                  f"pubsub:{message.get('messageId') or ''}", sink)
        await self._ack(str(received.get("ackId") or ""))

    async def _push(self, request: Request) -> Response:
        """`main`'s `POST /api/platforms/google_chat/events`: its order of checks, codes and bodies
        (`gateway/platforms/api_server.py` `_handle_platform_event_callback`)."""
        parts = request.path.split("/")
        if len(parts) != 5 or parts[:3] != ["", "api", "platforms"] or parts[4] != "events" \
                or parts[3].strip().lower().replace("-", "_") != PLATFORM:
            return Response(404)
        if request.method != "POST":
            return Response(405, b"405: Method Not Allowed", (("Allow", "POST"),))
        sink = self._sink
        if sink is None:
            return _error(503, "Platform adapter is not connected", "platform_unavailable")
        refusal = await self.verifier.refusal(request.headers.get("authorization", ""))
        if refusal is not None:
            return _error(401, "Invalid platform event authorization", refusal)
        try:
            payload = json.loads(request.body)
        except ValueError:
            return _error(400, "Invalid JSON in platform event", "invalid_json")
        if not isinstance(payload, dict):
            return _error(400, "Platform event must be a JSON object", "invalid_request")
        event = event_of(payload, "")
        if isinstance(event, Message):
            try:   # a nameless (relayed) event has no id to dedupe on, as on `main`
                await self._admit(event, time.time(), f"http:{uuid.uuid4().hex}", sink)
            except Exception:
                log.exception("Platform HTTP event dispatch failed for google_chat")
                return _error(500, "Platform event dispatch failed", "platform_event_dispatch_failed",
                              kind="server_error")
        return Response.json(200, {})

    async def _admit(self, event: Message, published: float, delivery: str, sink: Sink) -> None:
        done = translate(event, self.counts, published, delivery)
        chat = done.inbound.chat
        if done.email and chat.chat_id:
            self._senders[chat.chat_id] = done.email
        self._answered.discard((chat.chat_id, chat.thread_id))
        try:
            await sink(done.inbound)
        except BaseException:
            if done.counted:
                self.counts.undo(chat.chat_id, done.counted)
            raise

    async def _joined(self, event: Joined) -> None:
        log.info("[GoogleChat] ADDED_TO_SPACE")
        if event.bot and not self.bot:
            self.bot = event.bot
            with contextlib.suppress(OSError):
                await asyncio.to_thread(write_json, self.home / "google_chat_bot_id.json", {"bot_user_id": event.bot})

    async def _ack(self, ack_id: str) -> None:
        if not ack_id:
            return
        try:
            reply = await self.web.request("POST", f"{self.pubsub_url}/v1/{self.subscription}:acknowledge",
                                           json_body={"ackIds": [ack_id]}, headers=await self._auth())
        except (NotSent, Lost) as error:
            log.warning("google_chat: acknowledge failed (%s); Pub/Sub will redeliver", error)
            return
        if not reply.ok:
            log.warning("google_chat: acknowledge failed: HTTP %d", reply.status)

    # --- out -----------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return render(text)

    async def send(self, out: Outbound) -> SendResult:
        chat = out.target.chat
        if out.file is not None:
            return await self._send_file(out)
        text = self.render(out.text)
        if not text.strip():
            return SendResult.refused("empty message")
        marker = await self._take_marker(chat)
        if marker is not None:
            patched, status = await self._call(_patch(marker, text))
            if patched.outcome is Outcome.OK:
                return SendResult.ok(patched.message_id or marker)
            if status != 404:
                self._markers.setdefault((chat.chat_id, chat.thread_id), marker)   # the retry patches it again
                return patched
            log.info("google_chat: the thinking message disappeared; creating a new message")
        return (await self._create(chat, {"text": text}))[0]

    async def _create(self, chat: ChatRef, body: dict[str, Any], *,
                      user: Credentials | None = None) -> tuple[SendResult, int]:
        space, thread = _path(chat.chat_id), chat.thread_id
        if thread:
            body = {**body, "thread": {"name": thread}}

        def create(api: Any) -> ChatRequest:
            if thread:
                return api.spaces().messages().create(parent=space, body=body, messageReplyOption=_THREADED)
            return api.spaces().messages().create(parent=space, body=body)

        return await self._call(create, user=user, gone=True, space=chat.chat_id)

    async def _call(self, make: Make, *, user: Credentials | None = None, gone: bool = False,
                    space: str | None = None, timeout: float = TIMEOUT) -> tuple[SendResult, int]:
        """One Chat API write as its fate and the HTTP status (0: no answer), made as *user* (the bot
        when None); a message created in *space* has its thread counted, as `main` counted it."""
        try:
            credentials = user or await self.tokens.current()
        except Unusable as error:
            return SendResult.refused(f"no Google token: {error}"), 0
        try:
            answer = await self.chat.run(make, credentials, timeout=timeout)
        except NotSent as error:
            return SendResult.refused(str(error)), 0
        except Lost as error:
            return SendResult.unknown(str(error)), 0
        if not answer.ok:
            return _refused(answer, gone=gone), answer.status
        thread = str(_object(answer.body.get("thread")).get("name") or "")
        if space and thread:
            self.counts.bump(space, thread)
        return SendResult.ok(str(answer.body.get("name") or "") or None), answer.status

    async def _take_marker(self, chat: ChatRef) -> str | None:
        key = (chat.chat_id, chat.thread_id)
        posting = self._posting.get(key)
        if posting is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(posting), timeout=5.0)
        self._answered.add(key)
        return self._markers.pop(key, None)

    async def typing(self, chat: ChatRef) -> None:
        """Post the turn's "thinking" message once; a cancelled wait never loses track of it."""
        key = (chat.chat_id, chat.thread_id)
        if key in self._markers or key in self._answered:
            return
        if key not in self._posting:
            self._posting[key] = asyncio.ensure_future(self._post_marker(chat, key))
        await asyncio.shield(self._posting[key])

    async def _post_marker(self, chat: ChatRef, key: Key) -> None:
        try:
            result, _status = await self._create(chat, {"text": self.thinking})
            if result.outcome is Outcome.OK and result.message_id:
                self._markers[key] = result.message_id
        finally:
            self._posting.pop(key, None)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Google Chat has no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return (await self._call(_patch(message_id, self.render(out.text))))[0]

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        name = _path(message_id)
        return (await self._call(lambda api: api.spaces().messages().delete(name=name)))[0].outcome is Outcome.OK

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        resource, uri = json.loads(media.ref)
        credentials = await self.tokens.current()
        if resource:
            name = _path(resource)
            try:
                return await self.chat.download(lambda api: api.media().download_media(resourceName=name),
                                                credentials, limit)
            except (NotSent, Lost) as error:
                if not uri:
                    raise
                log.warning("google_chat: media download failed (%s); trying the download URI", error)
        if not _google_host(uri):
            raise ValueError("refusing to send the bot's token to a host that is not Google's")
        return await download_uri(uri, credentials, limit)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()
        if self._route is not None:
            self._route.close()
            self._route = None

    # --- files ---------------------------------------------------------------------------------

    async def _send_file(self, out: Outbound) -> SendResult:
        assert out.file is not None
        chat, path = out.target.chat, Path(out.file.path)
        if not path.is_file():
            return SendResult.refused(f"file not found: {path}")
        caption = out.file.caption or out.text or None
        found = await self.users.get(self._senders.get(chat.chat_id))
        if found is None:
            return await self._no_oauth(chat, path, caption)
        user, who = found
        marker = await self._take_marker(chat)
        if marker is not None:   # an attachment cannot be patched in: the marker becomes the caption
            await self._call(_patch(marker, caption or " "))
        uploaded = await self._upload(chat, path, _UPLOAD_MIME.get(out.file.kind, "application/octet-stream"), user)
        if uploaded is None:
            log.warning("google_chat: media.upload refused the token of %s (revoked or scope missing); "
                        "posting the setup notice", who or "the shared legacy file")
            self.users.forget(who)
            return await self._no_oauth(chat, path, caption)
        if isinstance(uploaded, SendResult):
            return uploaded
        body: dict[str, Any] = {"attachment": [{"attachmentDataRef": uploaded}]}
        return (await self._create(chat, body | ({"text": caption} if caption else {}), user=user))[0]

    async def _upload(self, chat: ChatRef, path: Path, mime: str,
                      user: Credentials) -> dict[str, Any] | SendResult | None:
        """`media.upload` as the user (`main`'s call): the attachment's reference, the refusal, or None
        when Google refused the user's token."""
        data = await asyncio.to_thread(path.read_bytes)
        space, filename = _path(chat.chat_id), path.name or "upload.bin"

        def upload(api: Any) -> ChatRequest:
            media = googleapiclient.http.MediaIoBaseUpload(io.BytesIO(data), mimetype=mime, resumable=False)
            return api.media().upload(parent=space, body={"filename": filename}, media_body=media)

        try:
            answer = await self.chat.run(upload, user, timeout=UPLOAD_TIMEOUT)
        except NotSent as error:
            return None if "no Google token" in str(error) else SendResult.refused(str(error))
        except Lost as error:
            return SendResult.unknown(str(error))
        if answer.status in (401, 403):
            return None
        if not answer.ok:
            return _refused(answer, gone=False)
        ref = answer.body.get("attachmentDataRef")
        return ref if isinstance(ref, dict) and ref else SendResult.refused("upload returned no attachmentDataRef")

    async def _no_oauth(self, chat: ChatRef, path: Path, caption: str | None) -> SendResult:
        """`main`'s notice when no one in the chat let the bot upload as them; the file is not sent."""
        notice = "\n".join((f"⚠️ I couldn't attach **{path.name}**.",
                            "Google Chat only allows file attachments when the bot has your explicit permission "
                            "(user OAuth). It's a one-time consent done from this chat.",
                            "**To enable it:** send `/setup-files` and follow the instructions.",
                            f"Meanwhile the file is on the host: `{path}`"))
        await self._create(chat, {"text": f"{caption}\n{notice}" if caption else notice})
        return SendResult.refused(_NO_OAUTH)


def _object(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def _error(status: int, message: str, code: str, *, kind: str = "invalid_request_error") -> Response:
    """`main`'s API error envelope (`api_server.py` `_openai_error`)."""
    return Response.json(status, {"error": {"message": message, "type": kind, "param": None, "code": code}})


def _refused(answer: Answer, *, gone: bool) -> SendResult:
    """A refused Chat write. A 404 on a create means the space is gone. A 403 (the bot was removed, or
    may not post there) is not: re-adding the bot must work at once, as `main`'s docs promise."""
    error = _object(answer.body.get("error"))
    detail = (f"Google Chat HTTP {answer.status} {error.get('status') or ''}: "
              f"{error.get('message') or answer.text[:200]}")
    if answer.status in _RETRYABLE or answer.status == 401:
        return SendResult.refused(detail, retry_after=answer.retry_after or RETRY)
    if answer.status == 403:
        log.error("google_chat: bot lacks access (removed from the space or permissions revoked): %s", detail)
    return SendResult.refused(detail, gone=gone and answer.status == 404)


def _patch(name: str, text: str) -> Make:
    """`spaces.messages.patch` of a message's text."""
    escaped = _path(name)
    return lambda api: api.spaces().messages().patch(name=escaped, updateMask="text", body={"text": text})


def _path(name: str) -> str:
    """A Chat resource name (`spaces/A/messages/B`) with each segment escaped: the discovery client
    expands it unescaped into the URL path (RFC 6570 `{+name}`), so a `?`, `#` or `..` in a name that
    came from outside cannot reach another URL."""
    return "/".join(urllib.parse.quote(part, safe="") for part in name.split("/") if part not in ("", ".", ".."))


def _google_host(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in _GOOGLE_HOSTS)


def _setting(settings: PlatformSettings, key: str, *envs: str) -> str:
    value = settings.extra.get(key)
    if value not in (None, ""):
        return str(value).strip()
    return next((found.strip() for env in envs if (found := settings.env(env))), "")


def _subscription(settings: PlatformSettings) -> str:
    """The subscription to pull, or "" in HTTP-push-only mode."""
    subscription = _setting(settings, "subscription_name", "GOOGLE_CHAT_SUBSCRIPTION_NAME", "GOOGLE_CHAT_SUBSCRIPTION")
    project = _setting(settings, "project_id", "GOOGLE_CHAT_PROJECT_ID", "GOOGLE_CLOUD_PROJECT")
    if subscription:
        match = _SUBSCRIPTION.fullmatch(subscription)
        if match is None:
            raise Fatal("GOOGLE_CHAT_SUBSCRIPTION_NAME must match 'projects/<project>/subscriptions/<sub>'.")
        if project and match["project"] != project:
            raise Fatal("project_id in GOOGLE_CHAT_PROJECT_ID does not match the project embedded in "
                        "GOOGLE_CHAT_SUBSCRIPTION_NAME.")
        return subscription
    if _setting(settings, "http_events_url", "GOOGLE_CHAT_HTTP_EVENTS_URL"):
        if settings.listener is None:
            raise Fatal("HTTP callback delivery (GOOGLE_CHAT_HTTP_EVENTS_URL) is served on the gateway's API "
                        "listener, which is not available here; set GOOGLE_CHAT_SUBSCRIPTION_NAME to receive "
                        "through Pub/Sub.")
        return ""
    if not project:
        raise Fatal("GOOGLE_CHAT_PROJECT_ID (or GOOGLE_CLOUD_PROJECT) is not set.")
    raise Fatal("GOOGLE_CHAT_SUBSCRIPTION_NAME (or GOOGLE_CHAT_SUBSCRIPTION) is not set. "
                "Set GOOGLE_CHAT_HTTP_EVENTS_URL for HTTP callback mode.")


def _verifier(settings: PlatformSettings) -> Verifier:
    url = _setting(settings, "http_events_url", "GOOGLE_CHAT_HTTP_EVENTS_URL")
    audience = _setting(settings, "http_events_audience", "GOOGLE_CHAT_HTTP_EVENTS_AUDIENCE") or url
    emails = _setting(settings, "http_events_service_account_email", "GOOGLE_CHAT_HTTP_EVENTS_SERVICE_ACCOUNT_EMAIL")
    return Verifier(CertsRequest(str(settings.extra.get("certs_url") or CERTS)), audience=audience, emails=emails)


def create(settings: PlatformSettings, home: Home) -> GoogleChatAdapter:
    subscription = _subscription(settings)
    key = _setting(settings, "service_account_json", "GOOGLE_CHAT_SERVICE_ACCOUNT_JSON",
                   "GOOGLE_APPLICATION_CREDENTIALS")
    try:
        credentials = bot_credentials(key or None)
    except Unusable as error:
        raise Fatal(str(error)) from None
    if credentials is None:
        log.info("[GoogleChat] No SA JSON configured; using Application Default Credentials")
    web = Web(timeout=30.0)
    return GoogleChatAdapter(
        web, Chat(str(settings.extra.get("chat_url") or CHAT)), Tokens(credentials),
        UserTokens(home.path, token_url=str(settings.extra.get("token_url") or "") or None),
        ThreadCounts(home.path / "google_chat_thread_counts.json"),
        home=home.path, subscription=subscription,
        pubsub_url=str(settings.extra.get("pubsub_url") or PUBSUB).rstrip("/"),
        max_messages=parse_int(_setting(settings, "max_messages", "GOOGLE_CHAT_MAX_MESSAGES"), 1, lo=1, hi=1000),
        thinking=settings.typing_text or THINKING, verifier=_verifier(settings), listener=settings.listener)
