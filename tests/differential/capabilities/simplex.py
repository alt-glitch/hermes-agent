"""SimpleX: both adapters against `tests/integration/simplex_standin.py` (the `simplex-chat` daemon's
WebSocket API), each connected for real; the daemon's `--files-folder` is a directory each stand-in
owns, given to both sides as `files_folder`.

Compared: every command the daemon received while the case ran, with `/_send`'s items as JSON, and
what each side returned. Normalised: the image's 128 px thumbnail (a JPEG data URI both sides encode
with Pillow; the encoder's bytes depend on its version), compared as its prefix and the picture's
size and mode once decoded. Inbound: one received chat item whose file the daemon has only offered
(`rcvInvitation`, the usual XFTP case): `main`'s `_handle_event` parks it and asks for the file
(`/freceive`), the daemon writes it and reports `rcvFileComplete`, and `main` delivers the message;
the rewrite's listener delivers the message at once and its `fetch` asks for the file the same way.
Compared: media kind, mime, text and the bytes each side reads from the daemon's folder. (`main`'s
case carries the folder after a `#` in its URL, the one value a case passes for its stand-in.)
"""

import asyncio
import base64
import io
import json
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image
from tests.integration.simplex_standin import ALICE, StandIn

from capabilities.harness import FILES, Rig, Step, downloaded, file, inbound, linked, send_linked
from hermes.gateway import (
    ChatRef,
    ChatType,
    Inbound,
    MediaKind,
    Outbound,
    Outcome,
    OutFile,
    PlatformSettings,
    ReplyTarget,
)
from hermes.gateway.platforms.simplex import SimplexAdapter, create
from hermes.gateway.types import ids

PLATFORM = "simplex"
FILE_ID = 31
CHAT = ChatRef(PLATFORM, ids.chat_id(str(ALICE)), ChatType.DM)

PICTURE = "simplex-picture.png"   # one Pillow can read, so both sides make a thumbnail


def listening_file(kind: str, name: str) -> Step:
    """A file sent while the adapter listens: the rewrite reads the daemon's answer to `/_send` on its
    listener, as it does under the gateway."""
    return Step("listening_file", file(kind, name).args)


CASES = {
    "outbound:image": listening_file("image", PICTURE),
    "linked:image": Step("listening_linked", linked("photo.png", "a photo").args),
    "outbound:voice": listening_file("voice", "voice.ogg"),
    "outbound:video": listening_file("video", "clip.mp4"),
    "outbound:document": listening_file("document", "report.pdf"),
    "inbound:image": inbound("image", "photo.png", "look at this"),
    "inbound:voice": inbound("voice", "voice.ogg"),
    "inbound:document": inbound("file", "report.pdf", "the report"),
}

MAIN = r'''
from gateway.config import PlatformConfig
from plugins.platforms.simplex.adapter import SimplexAdapter


async def make(case):
    url, _, folder = case["url"].partition("#")
    adapter = SimplexAdapter(PlatformConfig(enabled=True, extra={"ws_url": url, "files_folder": folder}))
    adapter.set_authorization_check(lambda *a, **k: True)
    assert await adapter.connect()
    for _ in range(100):   # the listener's own connection
        if adapter._ws is not None:
            break
        await asyncio.sleep(0.05)
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def custom(adapter, case):
    op = "linked" if case["step"]["op"] == "listening_linked" else "file"
    return await step(adapter, dict(case, step={"op": op, "args": case["step"]["args"]}))


async def inbound(adapter, case):
    seen = asyncio.get_running_loop().create_future()

    async def capture(event):
        if not seen.done():
            seen.set_result(event)
    adapter.handle_message = capture
    await adapter._handle_event({"resp": {"type": "newChatItems", "user": {"userId": 1}, "chatItems": [case["item"]]}})
    return await asyncio.wait_for(seen, 30)
'''


class FolderStandIn(StandIn):
    """The stand-in with a files folder of its own, removed at close."""

    def __init__(self) -> None:
        self.folder = tempfile.TemporaryDirectory(prefix="hermes-simplex-files-")
        super().__init__(Path(self.folder.name))

    def close(self) -> None:
        super().close()
        self.folder.cleanup()


def item(step: Step) -> dict[str, Any]:
    """A received chat item from Alice whose file the daemon has only offered."""
    name = step.args["name"]
    block = {"fileId": FILE_ID, "fileName": name, "fileSize": len(FILES[name]), "fileStatus": {"type": "rcvInvitation"}}
    return {"chatInfo": StandIn.direct(ALICE), "chatItem": {
        "chatDir": {"type": "directRcv"}, "meta": {"itemId": 900, "itemTs": "2026-12-01T10:00:00.000Z"},
        "content": {"type": "rcvMsgContent", "msgContent": {"type": step.args["mime"], "text": step.args["text"]}},
        "file": block}}


def prepare(standin: FolderStandIn, step: Step, files: Path) -> None:
    if not (files / PICTURE).exists():
        Image.new("RGBA", (300, 200), (200, 30, 30, 128)).save(files / PICTURE)
    if step.op == "inbound":
        standin.offer_file(FILE_ID, step.args["name"], FILES[step.args["name"]])


def _thumbnail(uri: str) -> list[Any]:
    prefix, _, data = uri.partition(",")
    if not data:
        return [prefix]
    with Image.open(io.BytesIO(base64.b64decode(data))) as picture:
        return [prefix, picture.format, list(picture.size), picture.mode]


def _command(command: str) -> Any:
    if not command.startswith("/_send "):
        return command
    head, target, mode, payload = command.split(" ", 3)
    items = json.loads(payload)
    for one in items:
        content = one.get("msgContent", {})
        if content.get("type") == "image":
            content["image"] = _thumbnail(content["image"])
    return [head, target, mode, items]


def received(standin: FolderStandIn, step: Step) -> list[Any]:
    with standin.lock:
        commands = [_command(c) for c in standin.commands]
    return [downloaded(c, step) for c in commands] if step.op == "listening_linked" else commands


def ours(standin: FolderStandIn) -> SimplexAdapter:
    settings = PlatformSettings(PLATFORM, extra={"ws_url": standin.url, "files_folder": str(standin.files)})
    return create(settings, None)  # ty: ignore[invalid-argument-type]


async def send_listening(adapter: Any, standin: FolderStandIn, step: Step, files: Path) -> dict[str, Any]:
    async def sink(found: Inbound) -> None:
        return None

    if step.op == "listening_linked":   # a linked picture, downloaded and sent while the adapter listens
        async with asyncio.TaskGroup() as group:
            group.create_task(adapter.listen(sink))
            result = await send_linked(adapter, ReplyTarget(CHAT), step, files)
            await adapter.close()
        return result
    assert step.op == "listening_file"
    out = Outbound(ReplyTarget(CHAT), native=OutFile(str(files / step.args["name"]), MediaKind(step.args["kind"])))
    async with asyncio.TaskGroup() as group:
        group.create_task(adapter.listen(sink))
        sent = await adapter.send(out)
        await adapter.close()
    return {"ok": sent.outcome is Outcome.OK}


async def read_inbound(adapter: Any, standin: FolderStandIn, step: Step) -> tuple[Inbound, bytes]:
    got: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(found: Inbound) -> None:
        if not got.done():
            got.set_result(found)

    async with asyncio.TaskGroup() as group:
        group.create_task(adapter.listen(sink))
        await asyncio.to_thread(standin.wait, standin.connected)
        await asyncio.to_thread(standin.push, item(step))
        found = await asyncio.wait_for(got, 30)
        data = await adapter.fetch(found.media[0], 1 << 20)
        await adapter.close()
    return found, data


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=FolderStandIn, url=lambda s: f"{s.url}#{s.files}", main_setup=MAIN,
    ours=ours,
    chat=CHAT, received=received, prepare=prepare, ours_inbound=read_inbound, ours_step=send_listening,
    main_extra=lambda step: {"item": item(step)} if step.op == "inbound" else {},
)
