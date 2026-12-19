"""WhatsApp Business through Meta's Cloud API: the Graph API out, a signed webhook in.

Configured by `WHATSAPP_CLOUD_PHONE_NUMBER_ID` and `WHATSAPP_CLOUD_ACCESS_TOKEN` (or the block's
`phone_number_id` / `access_token`). Also read, the environment before the block as `main` seeded
them: `_APP_SECRET` (the key of `X-Hub-Signature-256`; without it every webhook POST is refused),
`_VERIFY_TOKEN` (Meta's subscription handshake), `_WABA_ID` (the account a webhook must name),
`_WEBHOOK_HOST` (all interfaces), `_WEBHOOK_PORT` (8090), `_WEBHOOK_PATH` (`/whatsapp/webhook`),
`_API_VERSION` (`v20.0`), `_DM_POLICY`, `_ALLOWED_USERS`/`_ALLOW_FROM`, `_ALLOW_ALL_USERS`; the
block's `health_path` (`/health`), `reply_prefix` and `graph_base_url` (a local Graph stand-in).

In: a webhook server on the gateway's loop (`hermes.gateway.listener.server`); each signed POST is parsed
(`inbound`), every message handed to the sink, and only then answered 200, so Meta retries what was
not admitted and the ledger drops what was. Out: `POST /<version>/<phone id>/messages` (text with
WhatsApp markup, interactive buttons, media uploaded through `/media` first). Typing marks the chat's
latest message read and shows the indicator, which Meta couples. Lengths are characters, 4096 per
message (less a configured reply prefix, at least 1024). No edits, deletes or reactions.
"""

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import mimetypes
import subprocess
import tempfile
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from hermes.core.platform import Search, which
from hermes.core.secret import Secret
from hermes.gateway.adapter import Bound, Command, Fatal, Listener, Sink
from hermes.gateway.listener.server import Request, Response, serve_on
from hermes.gateway.platforms import approval_card
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, Web, write
from hermes.gateway.platforms.whatsapp.markup import render
from hermes.gateway.platforms.whatsapp_cloud.inbound import Gate, messages, translate
from hermes.gateway.types import (
    AdapterCaps,
    Button,
    Buttons,
    ChatRef,
    Decision,
    Identity,
    ImageLinks,
    MediaKind,
    MediaRef,
    OutApproval,
    Outbound,
    OutFile,
    OutImage,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
    Wait,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.whatsapp_cloud")

GRAPH = "https://graph.facebook.com"
MAX_BODY = 3 * 1024 * 1024
# platform.whatsapp.approve_button / deny_button
APPROVAL_LABELS: Final = {Decision.ONCE: "✅ Approve", Decision.DENY: "❌ Deny"}
BODY_MAX: Final = 1024   # interactive.body.text
# platform.whatsapp.approved / denied / approval_expired: the answer to a tap (a message cannot be edited);
# Approve is the card's "once" (main offers no session or always tier here)
RESOLVED: Final = {Decision.ONCE: "✅ Approved.", Decision.SESSION: "✅ Approved.", Decision.ALWAYS: "✅ Approved.",
                   Decision.DENY: "❌ Denied.",
                   None: "⌛ Approval expired — command was not run (already timed out or resolved elsewhere)."}
RETRY = Wait(2.0)   # Graph names no wait; `main` backed off 2 s before resending
_RATE_CODES = frozenset({4, 613, 80007, 130429, 131048, 131056})
_KIND = {MediaKind.IMAGE: "image", MediaKind.STICKER: "image", MediaKind.VIDEO: "video", MediaKind.VOICE: "audio",
         MediaKind.AUDIO: "audio", MediaKind.DOCUMENT: "document"}
_CAPS = {"image": 5 << 20, "video": 16 << 20, "audio": 16 << 20, "document": 100 << 20}
_DEFAULT_MIME = {"image": "image/jpeg", "video": "video/mp4", "audio": "audio/mpeg",
                 "document": "application/octet-stream"}
_RECENT = 1000


class WhatsAppCloudAdapter:
    listener: Listener | None = None   # set by `create` from the settings (run 3)
    def __init__(self, graph: Web, *, phone_id: str, waba_id: str, app_secret: Secret | None,
                 verify_token: Secret | None, host: str, port: int, path: str, health: str, gate: Gate,
                 prefix_len: int, ffmpeg: str | None) -> None:
        self.graph = graph
        self.phone_id = phone_id
        self.waba_id = waba_id
        self.app_secret = app_secret
        self.verify_token = verify_token
        self.host, self.port, self.path, self.health = host, port, path, health
        self.gate = gate
        self.ffmpeg = ffmpeg
        self.caps = AdapterCaps(max_len=max(1024, 4096 - prefix_len), typing=True, typing_every=20.0, buttons=True,
                                files=frozenset(_KIND), inline_text_files=True, image_links=ImageLinks.NATIVE)
        self._server: Bound | None = None
        self._sink: Sink | None = None
        self._closed = asyncio.Event()
        self._latest: OrderedDict[str, str] = OrderedDict()   # chat -> its newest wamid, which typing needs
        self._accepted = self._refused_signature = 0

    async def connect(self) -> Identity:
        self._closed.clear()
        name = await self._whoami()
        if self._server is None:
            self._server = await serve_on(self.listener, self._handle, self.host, self.port)
            log.info("WhatsApp Cloud webhook listening on %s:%d%s", self.host or "*", self.port, self.path)
        if not self.verify_token:
            log.warning("WHATSAPP_CLOUD_VERIFY_TOKEN is not set — the GET subscription handshake will fail until "
                        "it is.")
        if not self.app_secret:
            log.warning("WHATSAPP_CLOUD_APP_SECRET is not set — incoming webhook POSTs will be refused with 503. Set "
                        "the app secret to enable inbound message delivery.")
        return Identity(self.phone_id, name)

    async def _whoami(self) -> str | None:
        """The number's display name; a token Graph rejects keeps the platform down (any other failure
        does not: the webhook still listens, as in `main`)."""
        try:
            reply = await self.graph.request("GET", f"/{self.phone_id}?fields=display_phone_number,verified_name")
        except (NotSent, Lost) as error:
            log.warning("could not reach the Graph API (%s); listening anyway", error)
            return None
        data = reply.json() if isinstance(reply.json(), dict) else {}
        code = (data.get("error") or {}).get("code") if isinstance(data.get("error"), dict) else None
        if reply.status == 401 or code == 190:
            raise Fatal(f"WhatsApp Cloud access token rejected ({_error(reply)}). Generate a new System User token "
                        "and update WHATSAPP_CLOUD_ACCESS_TOKEN.")
        if not reply.ok:
            log.warning("Graph answered %s for the phone number id", _error(reply))
            return None
        return str(data.get("verified_name") or data.get("display_phone_number") or "") or None

    async def listen(self, sink: Sink) -> None:
        self._sink = sink
        await self._closed.wait()

    # --- the webhook --------------------------------------------------------------------------

    async def _handle(self, request: Request) -> Response:
        if request.method == "GET" and request.path == self.health:
            return Response.json(200, {"status": "ok", "platform": "whatsapp_cloud", "phone_number_id": self.phone_id,
                                       "webhook_path": self.path, "verify_token_configured": bool(self.verify_token),
                                       "app_secret_configured": bool(self.app_secret), "accepted": self._accepted,
                                       "rejected_signature": self._refused_signature})
        if request.path != self.path:
            return Response(404)
        if request.method == "GET":
            return self._verify(request.query)
        if request.method != "POST":
            return Response(405)
        return await self._post(request)

    def _verify(self, query: Mapping[str, str]) -> Response:
        """Meta's subscription handshake: echo `hub.challenge` when the verify token matches."""
        if not self.verify_token:
            return _plain(503, "verify_token not configured")
        if query.get("hub.mode", "") != "subscribe":
            return _plain(400, "bad mode")
        given = str(query.get("hub.verify_token", "")).encode()
        if not hmac.compare_digest(given, self.verify_token.reveal().encode()):
            return _plain(403, "verify_token mismatch")
        if not query.get("hub.challenge", ""):
            return _plain(400, "missing challenge")
        return _plain(200, str(query["hub.challenge"]))

    async def _post(self, request: Request) -> Response:
        if len(request.body) > MAX_BODY:
            return Response(413)
        if self.app_secret is None:
            log.error("webhook POST refused: app_secret unset. Set WHATSAPP_CLOUD_APP_SECRET to enable inbound "
                      "delivery.")
            return _plain(503, "app_secret not configured")
        if not self._signed(self.app_secret, request.body, request.headers.get("x-hub-signature-256", "")):
            self._refused_signature += 1
            log.warning("rejected webhook: invalid X-Hub-Signature-256 (body_len=%d)", len(request.body))
            return Response(401)
        try:
            payload = json.loads(request.body)
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            return Response(400)
        sink = self._sink
        if sink is None:
            return Response(503)   # not listening yet: Meta sends it again
        for message, names, metadata in messages(payload, self.phone_id, self.waba_id):
            inbound = translate(message, names, metadata, self.gate)
            if inbound is None:
                continue
            self._latest[inbound.chat.chat_id] = inbound.message_id
            self._latest.move_to_end(inbound.chat.chat_id)
            while len(self._latest) > _RECENT:
                self._latest.popitem(last=False)
            await sink(inbound)
            self._accepted += 1
        return Response(200)

    @staticmethod
    def _signed(secret: Secret, body: bytes, header: str) -> bool:
        given = header[7:].strip().lower() if header.startswith("sha256=") else ""
        expected = hmac.new(secret.reveal().encode(), body, hashlib.sha256).hexdigest()
        return bool(given) and hmac.compare_digest(given.encode(), expected.encode())

    # --- out ------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return render(text)

    async def send(self, out: Outbound) -> SendResult:
        if out.file is not None:
            return await self._send_file(out)
        if isinstance(out.native, OutImage):   # by its link: Meta fetches it (`main`'s `send_image` with a URL)
            block = {"link": out.native.url} | ({"caption": out.native.alt} if out.native.alt else {})
            return await self._message(out, "image", block)
        text = render(out.text)
        buttons = out.buttons
        if isinstance(out.native, OutApproval) and out.native.resolved is not None:
            text, buttons = RESOLVED[out.native.resolved.decision], ()
        elif isinstance(out.native, OutApproval):
            text, buttons = approval_card_of(out.native, text)
        if buttons:
            return await self._message(out, "interactive", _interactive(text, buttons))
        if not text.strip():
            return SendResult.ok(None)
        return await self._message(out, "text", {"body": text, "preview_url": True})

    async def _message(self, out: Outbound, kind: str, block: dict[str, Any]) -> SendResult:
        payload: dict[str, Any] = {"messaging_product": "whatsapp", "recipient_type": "individual",
                                   "to": out.target.chat.chat_id, "type": kind, kind: block}
        if out.target.reply_to:
            payload["context"] = {"message_id": out.target.reply_to}
        return _result(await write(self.graph.request("POST", f"/{self.phone_id}/messages", json_body=payload)))

    async def _send_file(self, out: Outbound) -> SendResult:
        """Upload to `/media`, then send by id. An MP3 voice note becomes Ogg/Opus first (a voice bubble)
        where ffmpeg is installed, as `main` did."""
        assert out.file is not None
        kind = _KIND.get(out.file.kind, "document")
        try:
            name, data, mime = await asyncio.to_thread(_upload, out.file, self.ffmpeg)
        except (OSError, ValueError) as error:
            return SendResult.refused(str(error))
        uploaded = await write(self.graph.request(
            "POST", f"/{self.phone_id}/media", form={"messaging_product": "whatsapp", "type": mime},
            files={"file": (name, data, mime)}, timeout=120.0))
        if isinstance(uploaded, SendResult):
            return SendResult.refused(uploaded.error or "upload failed")   # nothing was sent yet
        media_id = (uploaded.json() or {}).get("id") if isinstance(uploaded.json(), dict) else None
        if not uploaded.ok or not media_id:
            return _result(uploaded) if not uploaded.ok else SendResult.refused("Upload response missing 'id'")
        block: dict[str, Any] = {"id": str(media_id)}
        if out.file.caption and kind in ("image", "video", "document"):
            block["caption"] = out.file.caption
        if kind == "document":
            block["filename"] = name
        return await self._message(out, kind, block)

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("WhatsApp shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("the Cloud API cannot edit a message")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        wamid = self._latest.get(chat.chat_id)
        if wamid is None:
            return   # nothing from this chat since start: Meta ties the indicator to a received message
        payload = {"messaging_product": "whatsapp", "status": "read", "message_id": wamid,
                   "typing_indicator": {"type": "text"}}
        with contextlib.suppress(NotSent, Lost):
            reply = await self.graph.request("POST", f"/{self.phone_id}/messages", json_body=payload, timeout=10.0)
            if not reply.ok:
                log.debug("typing/read indicator answered %s", _error(reply))

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        return None

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        """Two steps, both with the bearer: `GET /<id>` names a signed URL, which gives the bytes."""
        if not media.ref.replace(".", "").replace("_", "").replace("-", "").isalnum():
            raise ValueError(f"refusing malformed media id {media.ref[:64]!r}")
        found = await self.graph.request("GET", f"/{media.ref}")
        url = (found.json() or {}).get("url") if found.ok and isinstance(found.json(), dict) else None
        if not url:
            raise Lost(f"media {media.ref}: {_error(found)}")
        return await self.graph.download(str(url), limit)

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("the Cloud API cannot look a message up by key")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closed.set()
        await self.graph.aclose()
        server, self._server = self._server, None
        if server is not None:
            server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), 5.0)


def _plain(status: int, text: str) -> Response:
    return Response(status, text.encode(), (("Content-Type", "text/plain; charset=utf-8"),))


def _label(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"


def approval_card_of(card: OutApproval, text: str) -> tuple[str, Buttons]:
    """The approval card's body and quick replies. A card past the 1024 characters a body holds is not cut
    with Approve still offered: the command is shortened, the card says so and offers only Deny (`main`'s
    `truncated_deny_only`, for a command it could not show whole)."""
    if len(text) <= BODY_MAX:
        return text, approval_buttons(card)
    notice = approval_card.DENY_ONLY.format(total=len(card.command))
    reason = approval_card.fit(card.reason, 200)
    tail = f"\n```\n\n{card.reason_label}: {reason}\n\n{notice}" + (f"\n\n{card.deadline}" if card.deadline else "")
    head = f"⚠️ *{card.header}*\n\n```\n"
    preview = approval_card.fit(card.command, max(0, BODY_MAX - len(head) - len(tail) - len(approval_card.CUT)))
    deny = tuple(Button(APPROVAL_LABELS[c.decision], c.button.data) for c in card.choices
                 if c.decision is Decision.DENY)
    return head + preview + tail, (deny,)


def approval_buttons(card: OutApproval) -> Buttons:
    """The approval card's quick replies as `main`'s WhatsApp Cloud offered them: "✅ Approve" (once) and
    "❌ Deny", one tap to answer; three quick replies leave no room for the session and always tiers
    (984e6cb5b8), so they are not offered here."""
    return (tuple(Button(APPROVAL_LABELS[c.decision], c.button.data) for c in card.choices
                  if c.decision in APPROVAL_LABELS),)


def _interactive(text: str, buttons: Buttons) -> dict[str, Any]:
    """Up to three quick-reply buttons, or a list for more (ten rows at most); the body holds 1024."""
    body = {"text": (text if len(text) <= 1024 else text[:1021] + "...") or "…"}
    flat = [button for row in buttons for button in row]
    if len(flat) <= 3:
        return {"type": "button", "body": body, "action": {"buttons": [
            {"type": "reply", "reply": {"id": b.data[:256], "title": _label(b.label, 20)}} for b in flat]}}
    rows = [{"id": b.data[:200], "title": _label(b.label, 24)} for b in flat[:10]]
    sections = [{"title": "Options", "rows": rows}]
    return {"type": "list", "body": body, "action": {"button": "Choose", "sections": sections}}


def _error(reply: Reply) -> str:
    """Graph's error as `main` worded it: `graph error <code> (HTTP <status>): <message>`."""
    data = reply.json()
    error = data.get("error") if isinstance(data, dict) and isinstance(data.get("error"), dict) else {}
    message = error.get("message") or reply.text[:500] or "unknown error"
    code = error.get("code")
    if code is None:
        return f"HTTP {reply.status}: {message}"
    return f"graph error {code} (HTTP {reply.status}): {message}"


def _result(answer: Reply | SendResult) -> SendResult:
    """One `/messages` answer as the fate of a write. A rate limit is retried after Graph's
    `Retry-After`, else after 2 s; outside the 24-hour window (131047) the user must write first."""
    if isinstance(answer, SendResult):
        return answer
    if answer.ok:
        data = answer.json()
        sent = data.get("messages") if isinstance(data, dict) else None
        first = sent[0].get("id") if isinstance(sent, list) and sent and isinstance(sent[0], dict) else None
        return SendResult.ok(str(first) if first else None)
    data = answer.json()
    error = data.get("error") if isinstance(data, dict) and isinstance(data.get("error"), dict) else {}
    if answer.status == 429 or error.get("code") in _RATE_CODES:
        return SendResult.refused(_error(answer), retry_after=answer.retry_after or RETRY)
    return SendResult.refused(_error(answer))


def _read(path: Path, cap: int) -> bytes:
    size = path.stat().st_size
    if size > cap:
        raise ValueError(f"File {path.name} is {size} bytes; the Cloud API takes at most {cap}")
    with path.open("rb") as handle:
        data = handle.read(cap + 1)
    if len(data) > cap:
        raise ValueError(f"File {path.name} exceeds the Cloud API limit of {cap} bytes")
    return data


def _upload(file: OutFile, ffmpeg: str | None) -> tuple[str, bytes, str]:
    """Prepare one Graph upload. Keep transient output private even when two sends use the
    same recording, or a file with the converted name already exists beside the source."""
    path = Path(file.path)
    kind = _KIND.get(file.kind, "document")
    mp3 = path.suffix.lower() == ".mp3"
    if mp3 and file.kind is MediaKind.VOICE and ffmpeg:
        try:
            with tempfile.TemporaryDirectory(prefix="hermes-voice-") as directory:
                target = Path(directory) / "voice.ogg"
                done = subprocess.run(
                    [ffmpeg, "-n", "-i", path.absolute(), "-ar", "48000", "-ac", "1", "-c:a", "libopus", target],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=60, check=False)
                if done.returncode == 0 and target.is_file() and target.stat().st_size:
                    return path.with_suffix(".ogg").name, _read(target, _CAPS[kind]), "audio/ogg; codecs=opus"
        except (OSError, subprocess.TimeoutExpired):
            log.debug("Voice conversion unavailable, sending the original MP3")
    mime = "audio/mpeg" if mp3 else mimetypes.guess_type(path.name)[0] or _DEFAULT_MIME[kind]
    return path.name, _read(path, _CAPS[kind]), mime


def _setting(settings: PlatformSettings, key: str, env: str, default: str = "") -> str:
    found = settings.env(env)
    if found is not None and found.strip():
        return found.strip()
    value = settings.extra.get(key)
    return default if value is None or not str(value).strip() else str(value).strip()


def _gate(settings: PlatformSettings) -> Gate:
    from hermes.gateway.platforms.whatsapp.settings import ids

    allow = frozenset()
    for key in ("allow_from", "allowFrom"):
        if key in settings.extra:
            allow = ids(settings.extra.get(key))
            break
    else:
        for env in ("WHATSAPP_CLOUD_ALLOW_FROM", "WHATSAPP_CLOUD_ALLOWED_USERS"):
            if raw := settings.env(env):
                allow = ids(raw)
                break
    opted = any((settings.env(name) or "").strip().lower() in ("true", "1", "yes")
                for name in ("GATEWAY_ALLOW_ALL_USERS", "WHATSAPP_ALLOW_ALL_USERS", "WHATSAPP_CLOUD_ALLOW_ALL_USERS"))
    policy = (str(settings.extra.get("dm_policy") or "").strip() or settings.env("WHATSAPP_CLOUD_DM_POLICY")
              or settings.env("WHATSAPP_DM_POLICY") or ("allowlist" if allow and not opted else "open"))
    return Gate(dm_policy=policy.strip().lower(), allow=allow, open_dms=opted)


def _path(raw: str) -> str:
    raw = raw.strip() or "/"
    return raw if raw.startswith("/") else f"/{raw}"


def create(settings: PlatformSettings, home: Home) -> WhatsAppCloudAdapter:
    phone_id = _setting(settings, "phone_number_id", "WHATSAPP_CLOUD_PHONE_NUMBER_ID")
    token = settings.secret("WHATSAPP_CLOUD_ACCESS_TOKEN", "access_token")
    if not phone_id or not token:
        raise Fatal("WHATSAPP_CLOUD_PHONE_NUMBER_ID and WHATSAPP_CLOUD_ACCESS_TOKEN are required.")
    version = _setting(settings, "api_version", "WHATSAPP_CLOUD_API_VERSION", "v20.0")
    base = str(settings.extra.get("graph_base_url") or GRAPH).rstrip("/")
    try:
        port = int(_setting(settings, "webhook_port", "WHATSAPP_CLOUD_WEBHOOK_PORT", "8090"))
    except ValueError:
        raise Fatal("WHATSAPP_CLOUD_WEBHOOK_PORT must be a port number") from None
    prefix = settings.extra.get("reply_prefix")
    graph = Web(f"{base}/{version}", headers={"Authorization": f"Bearer {token.reveal()}"}, timeout=30.0)
    adapter = WhatsAppCloudAdapter(
        graph, phone_id=phone_id, waba_id=_setting(settings, "waba_id", "WHATSAPP_CLOUD_WABA_ID"),
        app_secret=settings.secret("WHATSAPP_CLOUD_APP_SECRET", "app_secret"),
        verify_token=settings.secret("WHATSAPP_CLOUD_VERIFY_TOKEN", "verify_token"),
        host=_setting(settings, "webhook_host", "WHATSAPP_CLOUD_WEBHOOK_HOST"), port=port,
        path=_path(_setting(settings, "webhook_path", "WHATSAPP_CLOUD_WEBHOOK_PATH", "/whatsapp/webhook")),
        health=_path(str(settings.extra.get("health_path") or "/health")), gate=_gate(settings),
        prefix_len=len(str(prefix).replace("\\n", "\n")) if prefix is not None else 0,
        ffmpeg=which("ffmpeg", Search.for_child(dict(settings.secrets))))
    adapter.listener = settings.listener
    return adapter
