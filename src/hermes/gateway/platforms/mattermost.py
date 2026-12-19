"""Mattermost: the server's WebSocket in, its REST API v4 out, translated to the gateway's values.

Configured by `MATTERMOST_TOKEN` (or `mattermost.token`) and `MATTERMOST_URL` (or `mattermost.url`).
Read from the `mattermost:` block or the profile's environment, the variable winning as in `main`:
`reply_mode` / `MATTERMOST_REPLY_MODE` (`off`, the default: flat posts; `thread`: answers nest under
the message), `require_mention` (default true), `free_response_channels`, `allowed_channels`, and
`MATTERMOST_PROXY` (else the profile's `HTTPS_PROXY`), and `websocket_url` (a local stand-in's socket,
when it is not the server's `/api/v4/websocket`).

In: `connect` checks the token with `GET /users/me` (a rejected token is `Fatal`); `listen` opens
`/api/v4/websocket`, answers its authentication challenge and reads `posted` events. The bot's own
posts and system posts are ignored. A DM (`D`) is a `dm`, a group message (`G`) or private channel
(`P`) a `group`, a public channel (`O`) a `channel`; a reply's thread is its `root_id` (in thread
mode a top-level channel post starts its own thread). In a channel the bot answers only when
`@username` or `@user-id` is in the text (stripped before the agent sees it), unless the channel is
free-response or `require_mention` is off; `allowed_channels`, when set, is checked first. Mattermost
has no replay: a post made while the socket was down is not delivered.

Out: `POST /api/v4/posts` with mentions disabled, `PUT /posts/{id}/patch` for edits, files uploaded
with `POST /files` and attached by id, `POST /users/{bot}/typing`. Lengths are characters, 4,000 per
post (the server takes more; `main` kept posts readable). `![alt](url)` becomes the bare URL, which
Mattermost previews.
"""

import asyncio
import contextlib
import json
import logging
import mimetypes
import re
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.secret import Secret
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, Web, write
from hermes.gateway.platforms.proxy import resolve as proxy_url
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    ChatType,
    Identity,
    ImageLinks,
    Inbound,
    MediaKind,
    MediaRef,
    Outbound,
    OutFile,
    OutPictures,
    PlatformMessageId,
    ReplyTarget,
    Sender,
    SendResult,
    Wait,
    ids,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.mattermost")

MAX_POST = 4000
_CHAT_TYPES = {"D": ChatType.DM, "G": ChatType.GROUP, "P": ChatType.GROUP, "O": ChatType.CHANNEL}
_IMAGE_LINK = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
PICTURES = 5   # files one post carries (`main`'s chunk)
CAPS = AdapterCaps(max_len=MAX_POST, edit=True, typing=True, typing_every=5.0, threads=True,
                   files=frozenset({MediaKind.IMAGE, MediaKind.DOCUMENT, MediaKind.VOICE, MediaKind.AUDIO,
                                    MediaKind.VIDEO}), image_links=ImageLinks.FILE, pictures=PICTURES)
TOKEN_REJECTED = ("Mattermost rejected the token ({detail}). The bot token is invalid, revoked, or lacks permission — "
                  "check MATTERMOST_TOKEN and the bot account in the System Console.")


def render(text: str) -> str:
    """Mattermost renders standard Markdown; an image link becomes its bare URL, which it previews."""
    return _IMAGE_LINK.sub(r"\2", text)


def _ids(value: object) -> frozenset[str]:
    items = value if isinstance(value, list | tuple) else str(value or "").split(",")
    return frozenset(str(item).strip() for item in items if str(item).strip())


class MattermostAdapter:
    caps = CAPS

    def __init__(self, base: str, token: Secret, *, proxy: str | None, settings: PlatformSettings) -> None:
        self.base = base.rstrip("/")
        self.socket_url = str(settings.extra.get("websocket_url")
                              or re.sub(r"^http", "ws", self.base) + "/api/v4/websocket")
        self.token = token
        self.proxy = proxy
        self.web = Web(f"{self.base}/api/v4", headers={"Authorization": f"Bearer {token.reveal()}"}, proxy=proxy)

        def setting(key: str, name: str) -> Any:   # the variable wins over the block, as in `main`
            value = settings.env(name)
            return value if value is not None else settings.extra.get(key)

        self.thread_mode = str(settings.extra.get("reply_mode") or settings.env("MATTERMOST_REPLY_MODE")
                               or "off").strip().lower() == "thread"
        mention = setting("require_mention", "MATTERMOST_REQUIRE_MENTION")
        self.require_mention = str(True if mention is None else mention).strip().lower() not in ("false", "0", "no")
        self.free = _ids(setting("free_response_channels", "MATTERMOST_FREE_RESPONSE_CHANNELS"))
        self.allowed = _ids(setting("allowed_channels", "MATTERMOST_ALLOWED_CHANNELS"))
        self.me = Identity("", None)
        self._ws: Any = None
        self._closing = False

    async def connect(self) -> Identity:
        try:
            reply = await self.web.request("GET", "/users/me")
        except (NotSent, Lost) as error:
            raise ConnectionError(f"Mattermost is unreachable at {self.base}: {error}") from None
        if reply.status in (401, 403):
            raise Fatal(TOKEN_REJECTED.format(detail=f"HTTP {reply.status}"))
        me = reply.json() if reply.ok else None
        if not isinstance(me, dict) or not me.get("id"):
            raise ConnectionError(f"Mattermost answered /users/me with HTTP {reply.status}")
        self.me = Identity(str(me["id"]), me.get("username") or None)
        self._closing = False
        return self.me

    async def listen(self, sink: Sink) -> None:
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidStatus

        try:
            self._ws = await connect(self.socket_url, proxy=self.proxy, max_size=None, ping_interval=30,
                                     open_timeout=30)
        except InvalidStatus as refused:
            if refused.response.status_code in (401, 403):
                raise Fatal(TOKEN_REJECTED.format(detail=f"WebSocket HTTP {refused.response.status_code}")) from None
            raise
        try:
            await self._ws.send(json.dumps({"seq": 1, "action": "authentication_challenge",
                                            "data": {"token": self.token.reveal()}}))
            async for raw in self._ws:
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                inbound = await self._posted(event) if isinstance(event, dict) else None
                if inbound is not None:
                    await sink(inbound)
        except ConnectionClosed as closed:
            if not self._closing:
                raise ConnectionError(f"Mattermost closed the WebSocket ({closed})") from None
        if not self._closing:
            raise ConnectionError("Mattermost closed the WebSocket")

    async def _posted(self, event: dict[str, Any]) -> Inbound | None:
        if event.get("event") != "posted":
            return None
        data = event.get("data") or {}
        try:
            post = json.loads(data.get("post") or "")
        except (TypeError, ValueError):
            return None
        if not isinstance(post, dict) or post.get("user_id") == self.me.id or post.get("type") or not post.get("id"):
            return None
        channel = str(post.get("channel_id") or "")
        kind = str(data.get("channel_type") or "O")
        text = str(post.get("message") or "")
        if kind != "D":
            gated = self._gate(channel, text)
            if gated is None:
                return None
            text = gated
        thread = post.get("root_id") or (str(post["id"]) if self.thread_mode and kind != "D" else None)
        if text[:1].isspace() and text.lstrip().startswith("/"):
            text = text.lstrip()
        sender = str(post.get("user_id") or "")
        return Inbound(
            chat=ChatRef("mattermost", ids.chat_id(channel), _CHAT_TYPES.get(kind, ChatType.CHANNEL),
                         thread_id=ids.thread_id(str(thread)) if thread else None,
                         name=data.get("channel_display_name") or None),
            sender=Sender(ids.user_id(sender) if sender else None,
                          str(data.get("sender_name") or "").lstrip("@") or sender),
            message_id=ids.platform_message_id(str(post["id"])), text=text, at=float(post.get("create_at") or 0) / 1000,
            media=await self._media(post))

    def _gate(self, channel: str, text: str) -> str | None:
        """`main`'s channel gate: the allowlist first, then the mention (stripped) unless the channel
        is free-response or mentions are not required."""
        if self.allowed and channel not in self.allowed:
            return None
        patterns = [p for p in (f"@{self.me.name}" if self.me.name else "", f"@{self.me.id}") if p]
        mentioned = any(p.lower() in text.lower() for p in patterns)
        if self.require_mention and channel not in self.free and not mentioned:
            return None
        for pattern in patterns if mentioned else ():
            text = re.sub(re.escape(pattern), "", text, flags=re.IGNORECASE).strip()
        return text

    async def _media(self, post: dict[str, Any]) -> tuple[MediaRef, ...]:
        ids = [str(i) for i in post.get("file_ids") or ()]
        if not ids:
            return ()
        known = {str(f.get("id")): f for f in (post.get("metadata") or {}).get("files") or () if isinstance(f, dict)}
        found = []
        for file_id in ids:
            info = known.get(file_id) or await self._get(f"/files/{file_id}/info")
            mime = str(info.get("mime_type") or "application/octet-stream")
            kind = (MediaKind.IMAGE if mime.startswith("image/") else MediaKind.VOICE if mime.startswith("audio/")
                    else MediaKind.DOCUMENT)
            size = info.get("size")
            found.append(MediaRef(kind, file_id, mime, info.get("name") or f"file_{file_id}",
                                  size if isinstance(size, int) else None))
        return tuple(found)

    async def _get(self, path: str) -> dict[str, Any]:
        try:
            reply = await self.web.request("GET", path)
        except (NotSent, Lost):
            return {}
        data = reply.json()
        return data if reply.ok and isinstance(data, dict) else {}

    # --- out ---------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return render(text)

    async def send(self, out: Outbound) -> SendResult:
        file_ids: list[str] = []
        message = render(out.text)
        if out.file is not None:
            uploaded = await self._upload(out.target.chat.chat_id, out.file, 0)
            if isinstance(uploaded, SendResult):
                return uploaded
            file_ids, message = [uploaded], out.file.caption or ""
        elif isinstance(out.native, OutPictures):   # one post, its text every caption (`main`'s batch post)
            files = [item for item in out.native.items if isinstance(item, OutFile)]
            for file in files:
                uploaded = await self._upload(out.target.chat.chat_id, file, len(file_ids))
                if isinstance(uploaded, SendResult):
                    log.warning("mattermost: a picture of the post was not uploaded: %s", uploaded.error)
                else:
                    file_ids.append(uploaded)
            if not file_ids:
                return SendResult.refused("none of the pictures could be uploaded")
            message = "\n".join(file.caption for file in files if file.caption)
        payload: dict[str, Any] = {"channel_id": out.target.chat.chat_id, "message": message,
                                   "props": {"disable_mentions": True}}
        if file_ids:
            payload["file_ids"] = file_ids
        root = (out.target.chat.thread_id or out.target.reply_to) if self.thread_mode else None
        if root:
            payload["root_id"] = await self._root(root)
        return _result(await write(self.web.request("POST", "/posts", json_body=payload)))

    async def _root(self, post_id: str) -> str:
        """The thread root of *post_id*: a reply's own id as `root_id` is refused."""
        found = await self._get(f"/posts/{post_id}")
        return str(found.get("root_id") or post_id)

    async def _upload(self, channel: str, file: OutFile, index: int) -> str | SendResult:
        """*file* stored for a post; its id. A picture the reply linked is named by its URL's last path
        segment, else `image_<index>.png` (*index*: its place among the post's files), as `main` named it."""
        try:
            data = await asyncio.to_thread(Path(file.path).read_bytes)
        except OSError as error:
            return SendResult.refused(f"cannot read {file.path}: {error}")
        name = (file.url.rsplit("/", 1)[-1].split("?")[0] or f"image_{index}.png") if file.url else Path(file.path).name
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        answer = await write(self.web.request("POST", "/files", form={"channel_id": channel},
                                              files={"files": (name, data, kind)}, timeout=60.0))
        if isinstance(answer, SendResult):
            return answer
        infos = (answer.json() or {}).get("file_infos") if answer.ok else None
        if not infos:
            return _refused(answer) if not answer.ok else SendResult.refused("Mattermost stored no file")
        return str(infos[0]["id"])

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("Mattermost shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        answer = await write(self.web.request("PUT", f"/posts/{message_id}/patch", json_body={
            "message": render(out.text), "props": {"disable_mentions": True}}))
        result = _result(answer)
        return SendResult.ok(message_id) if result.outcome.value == "ok" else result

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        with contextlib.suppress(NotSent, Lost):
            await self.web.request("POST", f"/users/{self.me.id}/typing", json_body={"channel_id": chat.chat_id})

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        if media.size is not None and media.size > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        return await self.web.download(f"/files/{media.ref}", limit)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("Mattermost cannot look a post up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closing = True
        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
        await self.web.aclose()


def _result(answer: Reply | SendResult) -> SendResult:
    if isinstance(answer, SendResult):
        return answer
    data = answer.json()
    if answer.ok and isinstance(data, dict) and data.get("id"):
        return SendResult.ok(str(data["id"]))
    return _refused(answer)


def _refused(reply: Reply) -> SendResult:
    """A refusal: a 429 waits `Retry-After` (else `X-Ratelimit-Reset`, seconds to the reset); a 403
    or a missing channel means the bot can no longer post there."""
    body = reply.json() if isinstance(reply.json(), dict) else {}
    detail = f"HTTP {reply.status}: {body.get('message') or reply.text[:300]}"
    wait = (reply.retry_after or Wait.parse(reply.headers.get("x-ratelimit-reset"))) if reply.status == 429 else None
    gone = reply.status == 403 or (reply.status == 404 and "channel" in str(body.get("id") or "").lower())
    return SendResult.refused(detail, retry_after=wait, gone=gone)


def create(settings: PlatformSettings, home: Home) -> MattermostAdapter:
    token = settings.token or settings.secret("MATTERMOST_TOKEN")
    base = str(settings.extra.get("url") or settings.env("MATTERMOST_URL") or "").strip()
    if not token:
        raise Fatal("Mattermost needs MATTERMOST_TOKEN")
    if not base:
        raise Fatal("Mattermost needs MATTERMOST_URL (the server, e.g. https://mm.example.com)")
    proxy = proxy_url(settings, "MATTERMOST_PROXY")
    return MattermostAdapter(base, token, proxy=proxy, settings=settings)
