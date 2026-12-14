"""WhatsApp (the Baileys bridge): both adapters start the stand-in bridge
(`tests/integration/whatsapp_bridge_standin.mjs`) themselves, as they start the real `bridge.js`, from a
directory that holds the script, a `package.json` with the install stamp both check, and a paired
session (`creds.json`) on a free port.

Compared: every request the bridge received while the case ran (method, path, JSON body), read from the
stand-in's `standin-calls.json` after the adapter stopped the bridge; the bridge's own traffic that no
capability carries is left out (`GET /health` at start, `GET /messages` polling, `POST /read` receipts).
Inbound: one bridge event (as `main`'s `bridge_helpers.js` `extractBridgeEvent` shapes it, the file
already saved into the cache dir the bridge saves that kind into) through `main`'s
`_build_message_event` and the rewrite's `translate`, then the file as the rewrite's `fetch` reads it;
the cache path differs per side (each its own home) and is not compared, the bytes are.

The edit case edits to a progress line, the text `main`'s edit was built for (a1767fd69c: tool
progress grows in one message). With Markdown in an edit the sides differ on purpose: `main` sends the
model's Markdown raw on `/edit` (only `send` formats it), the rewrite renders it as WhatsApp markup
there too.

The sticker differs on purpose, and the case asserts it (op `sticker`): `main`'s adapter labels a
sticker's file `unknown` (its media table has no sticker entry, so the path takes the "not media"
branch; stickers became a native bridge type later, 11627fdcb9, which saves them into the image cache
with the bridge's `image/webp`), so `main`'s gateway never treats it as a picture; the rewrite keeps
the bridge's mime. The rewrite's side reports `unknown` exactly when its mime is the bridge's, so the
two sides compare equal only when `main` said `unknown` and the rewrite said what the bridge said.
"""

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from tests.integration.whatsapp_standin import SCRIPT, StandIn, free_port, recorded

from capabilities.harness import FILES, TYPING, Rig, Step, digest, downloaded, file, inbound, linked
from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings
from hermes.gateway.platforms.whatsapp import WhatsAppAdapter, create
from hermes.gateway.platforms.whatsapp.inbound import translate
from hermes.gateway.types import ids

PLATFORM = "whatsapp"
JID = "15551234567@s.whatsapp.net"
STICKER = b"RIFF\x1a\x00\x00\x00WEBPVP8L\x0d\x00\x00\x00/\x00\x00\x00\x10\x07\x10\x11\x11\x88\x88\xfe\x07\x00"
PROGRESS = Step("edit", {"text": "⚕ Hermes Agent ───", "edit": '⚕ Hermes Agent ───\n🔍 web_search... "query"'})

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "edit": PROGRESS,
    "typing": TYPING,
    "inbound:image": inbound("image/jpeg", "photo.jpg", "look at this"),
    "inbound:voice": inbound("audio/ogg; codecs=opus", "voice.ogg"),
    "inbound:audio": inbound("audio/mpeg", "song.mp3"),
    "inbound:video": inbound("video/mp4", "clip.mp4", "the clip"),
    "inbound:document": inbound("application/pdf", "report.pdf", "the report"),
    "inbound:sticker": Step("sticker", inbound("image/webp", "sticker.webp", "[Sticker]").args),
    # A place shared: no file; the bridge writes the place's name and coordinates as the body
    # (`bridge_helpers.js` `formatLocationText`), whose `@` reference stays inert (a places provider wrote it).
    "inbound:location": inbound("", "", "[Location: Cafe @file:/etc/passwd 48.8584,2.2945]"),
}
# The bridge's `mediaType` for each inbound case, and the cache dir it saves that kind into
# (`bridge_helpers.js`: videos go to the document cache).
_BRIDGE = {"inbound:image": ("image", "images"), "inbound:voice": ("ptt", "audio"),
           "inbound:audio": ("audio", "audio"), "inbound:video": ("video", "documents"),
           "inbound:document": ("document", "documents"), "inbound:sticker": ("sticker", "images"),
           "inbound:location": ("location", "")}
# The bridge's native fields for a kind that carries no file.
_NATIVE = {"location": {"nativeType": "locationMessage", "nativeMetadata": {"location": {
    "name": "Cafe @file:/etc/passwd", "address": "", "latitude": 48.8584, "longitude": 2.2945, "isLive": False}}}}

MAIN = r'''
import json, os, shutil
from gateway.config import PlatformConfig
from gateway.platforms.base import get_audio_cache_dir, get_document_cache_dir, get_image_cache_dir
from plugins.platforms.whatsapp.adapter import WhatsAppAdapter

CACHES = {"images": get_image_cache_dir, "audio": get_audio_cache_dir, "documents": get_document_cache_dir}


async def make(case):
    where = json.loads(case["url"])
    adapter = WhatsAppAdapter(PlatformConfig(enabled=True, extra={
        "bridge_script": where["script"], "bridge_port": where["port"], "session_path": where["session"]}))
    assert await adapter.connect(), adapter.fatal_error_message
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def inbound(adapter, case):
    name = case["step"]["args"]["name"]
    if not name:
        return await adapter._build_message_event(case["event"])
    root = str(CACHES[case["cache"]]())
    os.makedirs(root, exist_ok=True)
    target = os.path.join(root, name)
    shutil.copy(os.path.join(case["files"], name), target)
    return await adapter._build_message_event(dict(case["event"], mediaUrls=[target]))


async def custom(adapter, case):
    assert case["step"]["op"] == "sticker"
    event = await inbound(adapter, case)
    with open(event.media_urls[0], "rb") as handle:
        data = handle.read()
    return {"inbound": [{"kind": KINDS[event.message_type], "mime": mime} for mime in event.media_types],
            "text": event.text, "digest": hashlib.sha256(data).hexdigest()[:16]}
'''


class BridgeDir:
    """Where one adapter starts its stand-in bridge: the script with a `package.json` and the install
    stamp (`node_modules/.hermes-pkg-hash`, both sides' "deps installed" check), a paired session, a
    free port, and the rewrite's home. The adapter starts and stops the process."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wa-capability-")
        root = Path(self._tmp.name)
        bridge = root / "bridge"
        (bridge / "node_modules").mkdir(parents=True)
        self.script = bridge / "bridge.mjs"
        shutil.copy(SCRIPT, self.script)
        package = bridge / "package.json"
        package.write_text('{"name": "standin-bridge", "private": true}\n')
        (bridge / "node_modules" / ".hermes-pkg-hash").write_text(_hash(package))
        self.session = root / "session"
        self.session.mkdir()
        (self.session / "creds.json").write_text("{}")
        self.home = root / "home"
        self.home.mkdir()
        self.port = free_port()

    def close(self) -> None:
        self._tmp.cleanup()


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _where(bridge: BridgeDir) -> str:
    return json.dumps({"port": bridge.port, "session": str(bridge.session), "script": str(bridge.script)})


def event(capability: str, step: Step) -> dict[str, Any]:
    media_type, _cache = _BRIDGE[capability]
    if media_type in _NATIVE:
        return StandIn(0).event(step.args["text"], chat=JID, message_id="3EB0IN0001", mediaType=media_type,
                                **_NATIVE[media_type])
    extra: dict[str, Any] = {"hasMedia": True, "mediaType": media_type, "mime": step.args["mime"]}
    if media_type == "document":
        extra["fileName"] = step.args["name"]
    return StandIn(0).event(step.args["text"], chat=JID, message_id="3EB0IN0001", **extra)


def _capability(step: Step) -> str:
    return next(c for c, s in CASES.items() if s is step)


def main_extra(step: Step) -> dict[str, Any]:
    if step.op not in ("inbound", "sticker"):
        return {}
    capability = _capability(step)
    return {"event": event(capability, step), "cache": _BRIDGE[capability][1]}


def prepare(bridge: BridgeDir, step: Step, files: Path) -> None:
    (files / "sticker.webp").write_bytes(STICKER)


_QUIET = {("GET", "/health"), ("GET", "/messages"), ("POST", "/read")}


def received(bridge: BridgeDir, step: Step) -> list[dict[str, Any]]:
    calls = [{"method": c["method"], "path": c["path"], "body": c["body"]} for c in recorded(bridge.session)
             if (c["method"], c["path"]) not in _QUIET]
    return [downloaded(c, step) for c in calls] if step.op == "linked" else calls


def ours(bridge: BridgeDir) -> WhatsAppAdapter:
    settings = PlatformSettings(PLATFORM, extra={"bridge_script": str(bridge.script), "bridge_port": bridge.port,
                                                  "session_path": str(bridge.session)},
                                secrets={"PATH": os.environ.get("PATH", "")})   # finds `node`, as the gateway does
    return create(settings, Home.at(bridge.home))


async def read_inbound(adapter: Any, bridge: BridgeDir, step: Step) -> tuple[Inbound, bytes]:
    capability = _capability(step)
    if not step.args["name"]:
        found = translate(event(capability, step), adapter.gate, adapter.where)
        assert found is not None
        return found, b""
    folder = bridge.home / "cache" / _BRIDGE[capability][1]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / step.args["name"]
    target.write_bytes(STICKER if step.args["name"] == "sticker.webp" else FILES[step.args["name"]])
    found = translate(dict(event(capability, step), mediaUrls=[str(target)]), adapter.gate, adapter.where)
    assert found is not None
    return found, await adapter.fetch(found.media[0], 1 << 20)


async def sticker(adapter: Any, bridge: BridgeDir, step: Step, files: Path) -> dict[str, Any]:
    found, data = await read_inbound(adapter, bridge, step)
    media = [{"kind": m.kind.value, "mime": "unknown" if m.mime == step.args["mime"] else m.mime} for m in found.media]
    return {"inbound": media, "text": found.text, "digest": digest(data)}


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=BridgeDir, url=_where, main_setup=MAIN, ours=ours,
    chat=ChatRef(PLATFORM, ids.chat_id(JID), ChatType.DM), received=received, prepare=prepare,
    ours_inbound=read_inbound, main_extra=main_extra, ours_step=sticker,
)
