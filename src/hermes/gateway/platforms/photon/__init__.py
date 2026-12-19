"""iMessage through Photon: Photon's Spectrum SDK in a Node sidecar we start, spoken to over loopback.

Configured by `PHOTON_PROJECT_ID` and `PHOTON_PROJECT_SECRET` (written by `hermes photon setup`; the
variables win, then `project_id`/`project_secret` in the platform's block, then the
`credential_pool.photon_project` entry of the profile's `auth.json`, as on `main`). Optional:
`sidecar_port`/`PHOTON_SIDECAR_PORT` (8789), `PHOTON_SIDECAR_TOKEN` (random per start),
`PHOTON_SIDECAR_AUTOSTART` (false: a sidecar the user runs), `PHOTON_SIDECAR_DIR`, `PHOTON_NODE_BIN`,
`PHOTON_MARKDOWN` (true), `PHOTON_REACTIONS` (false), `require_mention`/`PHOTON_REQUIRE_MENTION` and
`mention_patterns`/`PHOTON_MENTION_PATTERNS` (group wake words), and the sidecar's own
`PHOTON_READ_RECEIPTS`, `PHOTON_TELEMETRY`, `PHOTON_MAX_INLINE_ATTACHMENT_BYTES`.

`connect` starts the sidecar (`sidecar_process`) and waits for it; `listen` reads its `GET /inbound`
stream, one JSON event per line (`inbound` turns each into a message). Out: `POST /send` (Markdown,
which iMessage renders, unless the text holds a URL or `PHOTON_MARKDOWN` is off: then plain text),
`/send-richlink` for a reply that is only a URL (a preview card), `/send-attachment`, `/typing`,
`/react`. 8,000 characters per message; no edits.
"""

import asyncio
import contextlib
import json
import logging
import mimetypes
import re
import secrets
import shutil
from collections import OrderedDict
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.core.scalars import parse_bool
from hermes.core.secret import Secret
from hermes.gateway.adapter import Command, Fatal, Sink
from hermes.gateway.platforms.http_client import Lost, NotSent, Reply, write
from hermes.gateway.platforms.photon.inbound import Gate, Memory, translate, url_only, wake_words
from hermes.gateway.platforms.photon.sidecar_process import Launch, Sidecar, folder_for
from hermes.gateway.platforms.plain_text import strip_markdown
from hermes.gateway.types import (
    AdapterCaps,
    ChatRef,
    Identity,
    ImageLinks,
    MediaKind,
    MediaRef,
    Outbound,
    PlatformMessageId,
    ReplyTarget,
    SendResult,
)

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings

log = logging.getLogger("hermes.gateway.platforms.photon")

MAX_LEN = 8000
STALL_SECONDS = 90.0   # the sidecar writes a blank line every 25 s
TARGET_NOT_ALLOWED = ("shared/free-tier Photon lines cannot initiate outbound sends to new targets — upgrade to "
                      "a dedicated line or use another delivery channel")
_URL = re.compile(r"https?://[^\s)'\"<>]+", re.IGNORECASE)
_KEEP_BLOBS = 64
_KEEP_REACTED = 200   # messages whose reaction we may still take back


def render(text: str, *, markdown: bool) -> str:
    """Markdown goes as written (the sidecar's Markdown builder renders it) unless it holds a URL,
    which only the plain builder takes; plain text keeps link targets as bare URLs."""
    if markdown and not _URL.search(text or ""):
        return text
    return strip_markdown(text, keep_link_targets=True)


class PhotonAdapter:
    def __init__(self, project_id: str, sidecar: Sidecar, gate: Gate, *, markdown: bool, reactions: bool) -> None:
        self.project_id = project_id
        self.sidecar = sidecar
        self.gate = gate
        self.markdown = markdown
        self.caps = AdapterCaps(max_len=MAX_LEN, typing=True, typing_every=5.0, reactions=reactions,
                                files=frozenset(MediaKind) - {MediaKind.STICKER}, image_links=ImageLinks.FILE)
        self.memory = Memory()
        self._blobs: OrderedDict[str, bytes] = OrderedDict()
        self._reacted: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._closing = False

    async def connect(self) -> Identity:
        self._closing = False
        await self.sidecar.start()
        return Identity(self.project_id, "Photon")

    async def listen(self, sink: Sink) -> None:
        try:
            async for line in self.sidecar.web.lines("GET", "/inbound", timeout=STALL_SECONDS):
                try:
                    event = json.loads(line) if line.strip() else None
                except ValueError:
                    continue
                taken = translate(event, self.gate, self.memory) if isinstance(event, dict) else None
                if taken is None:
                    continue
                for ref, data in taken.blobs.items():
                    self._blobs[ref] = data
                    while len(self._blobs) > _KEEP_BLOBS:
                        self._blobs.popitem(last=False)
                await sink(taken.inbound)
        except (Lost, NotSent) as error:
            if not self._closing:
                raise ConnectionError(f"the Photon sidecar's inbound stream failed: {error}") from None
        if not self._closing:
            raise ConnectionError(f"the Photon sidecar's inbound stream ended (sidecar exit {self.sidecar.exited()})")

    # --- out -------------------------------------------------------------------------------------

    def render(self, text: str) -> str:
        return render(text, markdown=self.markdown)

    async def send(self, out: Outbound) -> SendResult:
        space = out.target.chat.chat_id
        if out.file is not None:
            return await self._attachment(space, out)
        link = url_only(out.text) if self.markdown else None
        if link is not None:
            result = await self._post("/send-richlink", {"spaceId": space, "url": link}, out.text)
            if result.outcome.value != "refused":
                return result
            log.warning("photon: rich-link send failed, sending plain text: %s", result.error)
            return await self._post("/send", {"spaceId": space, "text": render(out.text, markdown=False)}, out.text)
        body: dict[str, Any] = {"spaceId": space, "text": self.render(out.text)}
        if self.markdown:
            body["format"] = "markdown"
        return await self._post("/send", body, out.text)

    async def _attachment(self, space: str, out: Outbound) -> SendResult:
        assert out.file is not None
        path = Path(out.file.path)
        resolved = await asyncio.to_thread(_existing, path)
        if resolved is None:
            return SendResult.refused(f"file not found: {path}")
        body: dict[str, Any] = {"spaceId": space, "path": str(resolved),
                                "kind": "voice" if out.file.kind is MediaKind.VOICE else "attachment"}
        if kind := mimetypes.guess_type(path.name)[0]:
            body["mimeType"] = kind
        if out.file.caption:
            body["caption"] = out.file.caption
        return await self._post("/send-attachment", body, out.file.caption or f"[{body['kind']}: {path.name}]")

    async def _post(self, path: str, body: dict[str, Any], sent_text: str) -> SendResult:
        answer = await write(self.sidecar.web.request("POST", path, json_body=body))
        if not isinstance(answer, Reply):
            return answer
        data = answer.json() if isinstance(answer.json(), dict) else {}
        if answer.ok and data.get("ok"):
            message_id = str(data["messageId"]) if data.get("messageId") else None
            self.memory.sent_one(str(body.get("spaceId") or ""), message_id, sent_text)
            return SendResult.ok(message_id)
        if data.get("error_class") == "target_not_allowed":
            return SendResult.refused(f"Photon: {TARGET_NOT_ALLOWED}")
        detail = f"{data.get('error_class') or data.get('error') or answer.text[:200]}"
        return SendResult.refused(f"Photon sidecar {path} answered HTTP {answer.status}: {detail}")

    async def draft(self, target: ReplyTarget, draft: str, text: str) -> SendResult:
        return SendResult.refused("iMessage shows no drafts")

    async def edit(self, message_id: PlatformMessageId, out: Outbound) -> SendResult:
        return SendResult.refused("iMessage messages are not edited here")

    async def delete(self, chat: ChatRef, message_id: PlatformMessageId) -> bool:
        return False

    async def typing(self, chat: ChatRef) -> None:
        with contextlib.suppress(NotSent, Lost):
            await self.sidecar.web.request("POST", "/typing", json_body={"spaceId": chat.chat_id, "state": "start"})

    async def react(self, chat: ChatRef, message_id: PlatformMessageId, emoji: str | None) -> None:
        """Our reaction on a message, replacing the one we set before: that one is taken back first
        (`main`'s remove-then-add, 4fe5410d57), because the sidecar keeps one handle per message and
        an emoji that is not a native tapback (👀) stays beside the next one unless it is unsent."""
        key = (chat.chat_id, str(message_id))
        with contextlib.suppress(NotSent, Lost):
            if key in self._reacted or emoji is None:
                self._reacted.pop(key, None)
                await self.sidecar.web.request("POST", "/unreact",
                                               json_body={"spaceId": chat.chat_id, "messageId": message_id})
            if emoji:
                await self.sidecar.web.request("POST", "/react", json_body={
                    "spaceId": chat.chat_id, "messageId": message_id, "emoji": emoji})
                self._reacted[key] = None
                while len(self._reacted) > _KEEP_REACTED:
                    self._reacted.popitem(last=False)

    async def fetch(self, media: MediaRef, limit: int) -> bytes:
        data = self._blobs.pop(media.ref, None)
        if data is None:
            raise LookupError("the file's bytes came with the message and are no longer held")
        if len(data) > limit:
            raise ValueError(f"the file is larger than {limit} bytes")
        return data

    async def resolve(self, out: Outbound) -> SendResult:
        return SendResult.refused("not supported")

    async def register(self, commands: Sequence[Command]) -> None:
        return None

    async def close(self) -> None:
        self._closing = True
        await self.sidecar.stop()


def _existing(path: Path) -> Path | None:
    return path.resolve() if path.is_file() else None


def credentials(settings: PlatformSettings, home: Home) -> tuple[str, Secret | None]:
    """The Spectrum project id and secret: the variables, the block, then `auth.json`."""
    project = settings.env("PHOTON_PROJECT_ID") or str(settings.extra.get("project_id") or "")
    secret = settings.secret("PHOTON_PROJECT_SECRET", "project_secret")
    if project and secret:
        return project, secret
    try:
        pool = json.loads((home.path / "auth.json").read_text(encoding="utf-8")).get("credential_pool") or {}
        entry = next(iter(pool.get("photon_project") or ()), {})
    except (OSError, ValueError, AttributeError):
        entry = {}
    if isinstance(entry, dict):
        project = project or str(entry.get("spectrum_project_id") or entry.get("project_id") or "")
        stored = str(entry.get("project_secret") or "")
        secret = secret or (Secret(stored) if stored else None)
    return project, secret


def create(settings: PlatformSettings, home: Home) -> PhotonAdapter:
    project, secret = credentials(settings, home)
    if not project or not secret:
        raise Fatal("PHOTON_PROJECT_ID and PHOTON_PROJECT_SECRET are required. Run: hermes photon setup")
    extra = settings.extra
    try:
        port = int(extra.get("sidecar_port") or settings.env("PHOTON_SIDECAR_PORT") or 8789)
    except ValueError:
        port = 8789
    path = settings.env("PATH")
    node = settings.env("PHOTON_NODE_BIN") or shutil.which("node", path=path)
    npm = str(Path(node).with_name("npm")) if node and Path(node).with_name("npm").exists() else shutil.which(
        "npm", path=path)
    folder, mirror = folder_for(settings.env("PHOTON_SIDECAR_DIR"), home.path / "photon" / "sidecar")
    env = {**settings.secrets, "PHOTON_PROJECT_ID": project, "PHOTON_PROJECT_SECRET": secret.reveal()}   # the child's
    launch = Launch(folder=folder, node=node, npm=npm, port=port,
                    token=settings.secret("PHOTON_SIDECAR_TOKEN") or Secret(secrets.token_hex(16)), env=env,
                    autostart=parse_bool(settings.env("PHOTON_SIDECAR_AUTOSTART"), default=True), mirror=mirror)
    mention = extra.get("require_mention")
    if mention is None:
        mention = settings.env("PHOTON_REQUIRE_MENTION")
    raw = extra["mention_patterns"] if "mention_patterns" in extra else settings.env("PHOTON_MENTION_PATTERNS")
    gate = Gate(str(mention).strip().lower() in ("true", "1", "yes", "on"), wake_words(raw))
    markdown = (settings.env("PHOTON_MARKDOWN") or "true").strip().lower() not in ("false", "0", "no")
    reactions = (settings.env("PHOTON_REACTIONS") or "false").strip().lower() in ("true", "1", "yes", "on")
    return PhotonAdapter(project, Sidecar(launch), gate, markdown=markdown, reactions=reactions)
