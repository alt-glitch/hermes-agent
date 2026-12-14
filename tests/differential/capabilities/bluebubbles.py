"""BlueBubbles: both adapters against `tests/integration/bluebubbles_standin.py` (BlueBubbles Server's REST
API), each connected for real (ping, server info, its webhook server bound on a free port and
registered with the stand-in).

Compared: every REST call the server received while the case ran, after connect (method, path, JSON
body; a multipart upload as its form fields and its file part's name, content type and bytes), and
what each side returned. Left out of the calls: connect's and close's (`ping`, `server/info`,
`webhook`). Normalised: `tempGuid`, which each side mints per message. Inbound: the server's
`new-message` event is posted to the webhook the adapter registered (`main`'s aiohttp handler, the
rewrite's listener), its attachment downloaded through the REST API by each side; read receipts are
off on both sides for these cases (`main` marks a chat read when the webhook arrives, the rewrite
when the agent starts on it: a gateway timing, not this capability).

Different on purpose, and asserted: a picture the reply links is downloaded and attached on both sides,
but `main` names every downloaded picture as its image cache does, `img_<12 hex>.jpg` (a GIF too,
so iMessage is told a JPEG), and the rewrite names it `image_<n>.<ext>` from its content type, as
`main`'s Discord did. `received` reports `main`'s cache name as `MAIN_CACHE_NAME` says, and only that
name on an attachment upload.
"""

import asyncio
import re
import socket
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from pathlib import Path
from typing import Any

from tests.integration.bluebubbles_standin import StandIn

from capabilities.harness import FILES, TYPING, Rig, Step, digest, file, inbound, linked
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings
from hermes.gateway.platforms.bluebubbles import BlueBubblesAdapter, create
from hermes.gateway.types import ids

PLATFORM = "bluebubbles"
PASSWORD = "s3cret pass"
ALICE = "+15550001111"

CASES = {
    "outbound:image": file("image", "photo.png"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "outbound:animation": linked("dance.gif", "a dance"),
    "typing": TYPING,
    "inbound:image": inbound("image/png", "photo.png", "look at this"),
    "inbound:voice": inbound("audio/ogg", "voice.ogg"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf", "the report"),
}

MAIN = r'''
import socket, urllib.request
from gateway.config import PlatformConfig
from plugins.platforms.bluebubbles.adapter import BlueBubblesAdapter


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def make(case):
    adapter = BlueBubblesAdapter(PlatformConfig(enabled=True, extra={
        "server_url": case["url"], "password": "s3cret pass", "webhook_host": "127.0.0.1",
        "webhook_port": free_port(), "send_read_receipts": False}))
    adapter.set_authorization_check(lambda *a, **k: True)
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def inbound(adapter, case):
    seen = asyncio.get_running_loop().create_future()

    async def capture(event):
        if not seen.done():
            seen.set_result(event)
    adapter.handle_message = capture
    body = json.dumps({"type": "new-message", "data": case["record"]}).encode()

    def post():
        request = urllib.request.Request(adapter._webhook_register_url, data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as reply:
            return reply.status
    assert await asyncio.to_thread(post) == 200
    return await asyncio.wait_for(seen, 30)
'''

_CONNECT = ("/api/v1/ping", "/api/v1/server/info", "/api/v1/webhook")


def record(step: Step) -> dict[str, Any]:
    name = step.args["name"]
    attachment = {"guid": "att-1", "mimeType": step.args["mime"], "transferName": name, "totalBytes": len(FILES[name])}
    return StandIn.message(step.args["text"], attachments=[attachment])


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op == "inbound":
        standin.blobs["att-1"] = FILES[step.args["name"]]


def _form(raw: bytes) -> dict[str, Any]:
    """A multipart body as its fields, the file part as (filename, content type, digest of the bytes)."""
    boundary = raw.split(b"\r\n", 1)[0][2:].decode()
    header = f"Content-Type: multipart/form-data; boundary={boundary}\r\n\r\n".encode()
    message = BytesParser(policy=policy.default).parsebytes(header + raw)
    assert isinstance(message, EmailMessage)
    fields: dict[str, Any] = {}
    for part in message.iter_parts():
        assert isinstance(part, EmailMessage)
        name = str(part.get_param("name", header="content-disposition"))
        data = part.get_payload(decode=True)
        assert isinstance(data, bytes)
        if part.get_filename() is not None:
            fields[name] = (part.get_filename(), part.get_content_type(), digest(data))
        elif name != "tempGuid":
            fields[name] = data.decode()
    return fields


# `main`'s cache name for a downloaded picture, and the rewrite's name for the same picture (`dance.gif`).
MAIN_CACHE_NAME = (re.compile(r"img_[0-9a-f]{12}\.jpg"), "image_0.gif")


def _named(body: dict[str, Any]) -> dict[str, Any]:
    pattern, ours = MAIN_CACHE_NAME
    if not pattern.fullmatch(str(body.get("name", ""))):
        return body
    _name, mime, data = body["attachment"]
    return {**body, "name": ours, "attachment": (ours, mime, data)}


def received(standin: StandIn, step: Step) -> list[Any]:
    with standin.lock:
        calls = list(standin.calls)
    out = []
    for method, path, body in calls:
        if path.startswith(_CONNECT):
            continue
        if isinstance(body, dict):
            body = {k: v for k, v in body.items() if k != "tempGuid"}
        else:
            body = _form(body) if body else None
        if step.op == "linked" and path == "/api/v1/message/attachment" and isinstance(body, dict):
            body = _named(body)
        out.append((method, path, body))
    return out


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def ours(standin: StandIn) -> BlueBubblesAdapter:
    settings = PlatformSettings(PLATFORM, extra={"server_url": standin.url, "password": PASSWORD,
                                                 "webhook_port": free_port(), "send_read_receipts": False})
    return create(settings, None)  # ty: ignore[invalid-argument-type]


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    got: list[Inbound] = []

    async def sink(found: Inbound) -> None:
        got.append(found)

    async with asyncio.TaskGroup() as group:
        group.create_task(adapter.listen(sink))
        assert await asyncio.to_thread(standin.deliver, record(step)) == 200
        await adapter.close()
    return got[0], await adapter.fetch(got[0].media[0], 1 << 20)


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=StandIn, url=lambda s: s.url, main_setup=MAIN, ours=ours,
    chat=ChatRef(PLATFORM, ids.chat_id(ALICE), ChatType.DM), received=received, prepare=prepare,
    ours_inbound=read_inbound,
    main_extra=lambda step: {"record": record(step)} if step.op == "inbound" else {},
)
