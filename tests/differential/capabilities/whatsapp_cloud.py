"""WhatsApp Business (Cloud API): both adapters against `tests/integration/whatsapp_cloud_standin.py`, Meta's
Graph API.

`main`'s adapter has no setting for the Graph host (`GRAPH_API_BASE` is a module constant, `httpx` is
given full URLs), so `main`'s side points that constant at the stand-in in its own process before the
adapter is built, as `main_home.py` points slack_sdk's base URL; nothing else in `main` changes. The
rewrite is given `graph_base_url`.

Compared: every Graph call while the case ran (method, path and JSON body; the rewrite's
`GET /<phone id>` at connect, a check `main` does not make, is left out) and every `/media` upload as its
multipart parts by name (file name, content type, and the bytes' digest or the field's value: the
multipart boundary and the order of the parts are each client's own). The ids in the stand-in's answers
(`MEDIA<n>`, `wamid.OUT<n>`) come from one counter per stand-in, so both sides see the same ones.

Typing needs a message from the chat first (Meta ties the indicator to a received message's id): the
case gives each side the user's message (`main`'s `_build_message_event_from_cloud`, the rewrite's
signed webhook) and then asks for the indicator. Inbound: one Cloud message with media through `main`'s
handler and the rewrite's `translate`, the file through each side's two-step Graph download.

`buttons` is not a case yet: the approval prompt differs where a user sees it (`PENDING`, below; the
fix belongs to the gateway, not the adapter).
"""

import asyncio
import email.parser
import email.policy
import hashlib
import json
import os
from pathlib import Path
from typing import Any

from tests.integration.whatsapp_cloud_standin import PHONE_ID, VERSION, StandIn, deliver
from tests.integration.whatsapp_standin import free_port

from capabilities.harness import FILES, Rig, Step, file, inbound, linked
from hermes.gateway import Button, ChatRef, ChatType, Inbound, Outbound, Outcome, PlatformSettings, ReplyTarget, texts
from hermes.gateway.platforms.whatsapp_cloud import WhatsAppCloudAdapter, create
from hermes.gateway.platforms.whatsapp_cloud.inbound import translate
from hermes.gateway.types import ids

PLATFORM = "whatsapp_cloud"
TOKEN = "EAAG-capability-token"
SECRET = "app-secret-for-capabilities"
USER = "15551234567"
NAMES = {USER: "Alice"}
METADATA = {"display_phone_number": "15550001111", "phone_number_id": PHONE_ID}
TYPING = Step("typing_after_message", {"text": "are you there?"})
APPROVAL = Step("approval", {"command": "rm -rf build/", "reason": "recursive delete"})

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "typing": TYPING,
    "inbound:image": inbound("image/jpeg", "photo.jpg", "look at this"),
    "inbound:voice": inbound("audio/ogg; codecs=opus", "voice.ogg"),
    "inbound:video": inbound("video/mp4", "clip.mp4", "the clip"),
    "inbound:document": inbound("application/pdf", "report.pdf"),
}
# Compared, and different where the user sees it, so not yet a row of this test: `main` sends two quick-reply
# buttons, "✅ Approve" and "❌ Deny" (984e6cb5b8: "a 3-button cap leaves no room for the session/always tiers",
# one tap to answer); the rewrite gets four buttons from the gateway (Allow Once, Session, Always, Deny) and so
# sends a list behind a "Choose" button, two taps. The card's text is the same on both sides.
# Move it into `CASES` once the gateway offers this platform only what fits in quick replies.
PENDING = {"buttons": APPROVAL}
# Meta's message type for each inbound case (a voice note is `audio` with `voice: true`).
_KIND = {"image/jpeg": "image", "audio/ogg; codecs=opus": "audio", "video/mp4": "video", "application/pdf": "document"}

MAIN = r'''
import asyncio, json, os
import plugins.platforms.whatsapp_cloud.adapter as cloud
from gateway.config import PlatformConfig

NAMES = {"15551234567": "Alice"}
METADATA = {"display_phone_number": "15550001111", "phone_number_id": "106540352242922"}


async def make(case):
    where = json.loads(case["url"])
    cloud.GRAPH_API_BASE = where["graph"]   # the stand-in for graph.facebook.com (no setting for it in main)
    os.environ["WHATSAPP_CLOUD_ALLOWED_USERS"] = "15551234567"
    adapter = cloud.WhatsAppCloudAdapter(PlatformConfig(enabled=True, extra={
        "phone_number_id": "106540352242922", "access_token": where["token"], "app_secret": where["secret"],
        "webhook_host": "127.0.0.1", "webhook_port": where["port"]}))
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def inbound(adapter, case):
    return await adapter._build_message_event_from_cloud(case["message"], NAMES, METADATA)


async def custom(adapter, case):
    op, args = case["step"]["op"], case["step"]["args"]
    if op == "typing_after_message":
        assert await adapter._build_message_event_from_cloud(case["message"], NAMES, METADATA) is not None
        await adapter.send_typing(case["chat"])
        return {"ok": True}
    if op == "approval":
        result = await adapter.send_exec_approval(chat_id=case["chat"], command=args["command"],
                                                  session_key="agent:main:whatsapp_cloud:dm:15551234567",
                                                  description=args["reason"])
        return {"ok": result.success}
    raise AssertionError(op)
'''


class Graph:
    """The Graph stand-in for one adapter, and the port that adapter's webhook listens on."""

    def __init__(self) -> None:
        self.standin = StandIn(TOKEN)
        self.port = free_port()

    def close(self) -> None:
        self.standin.close()


def _where(graph: Graph) -> str:
    return json.dumps({"graph": graph.standin.url, "token": TOKEN, "secret": SECRET, "port": graph.port})


def message(step: Step) -> dict[str, Any]:
    if step.op != "inbound":
        return StandIn.message(step.args.get("text", "hi"), sender=USER, wamid="wamid.IN0001")
    kind = _KIND[step.args["mime"]]
    inner: dict[str, Any] = {"id": "77001", "mime_type": step.args["mime"]}
    if step.args["text"]:
        inner["caption"] = step.args["text"]
    if kind == "audio":
        inner["voice"] = True
    if kind == "document":
        inner["filename"] = step.args["name"]
    return {"from": USER, "id": "wamid.IN0001", "timestamp": "1760000000", "type": kind, kind: inner}


def main_extra(step: Step) -> dict[str, Any]:
    return {"message": message(step)}


def prepare(graph: Graph, step: Step, files: Path) -> None:
    if step.op == "inbound":
        graph.standin.blobs["77001"] = (FILES[step.args["name"]], step.args["mime"])


def _parts(upload: dict[str, Any]) -> dict[str, Any]:
    head = f"Content-Type: {upload['content_type']}\r\n\r\n".encode()
    parsed = email.parser.BytesParser(policy=email.policy.default).parsebytes(head + upload["raw"])
    found: dict[str, Any] = {}
    for part in parsed.iter_parts():
        name = part.get_param("name", header="content-disposition")
        raw = part.get_payload(decode=True)
        data = raw if isinstance(raw, bytes) else b""
        filename = part.get_filename()
        if filename:
            kind = part.get_content_type() if part.get("content-type") else None
            found[str(name)] = {"filename": filename, "type": kind, "digest": hashlib.sha256(data).hexdigest()[:16]}
        else:
            found[str(name)] = data.decode()
    return found


def _choice(button_id: str) -> str:
    """A button's payload as the choice it carries; the approval id each side mints is left out."""
    head, _, rest = button_id.partition(":")
    if head == "appr":
        return {"approve": "once"}.get(rest.rpartition(":")[2], rest.rpartition(":")[2])
    if head == "ea":
        return rest.partition(":")[0]
    return button_id


def _calls(graph: Graph) -> list[dict[str, Any]]:
    found = []
    for method, path, body in list(graph.standin.calls):
        if method == "GET" and path.split("?")[0] == f"/{VERSION}/{PHONE_ID}":
            continue
        if isinstance(body, dict) and body.get("type") == "interactive":
            action = body["interactive"].get("action", {})
            for button in action.get("buttons", ()):
                button["reply"]["id"] = _choice(button["reply"]["id"])
            for section in action.get("sections", ()):
                for row in section.get("rows", ()):
                    row["id"] = _choice(row["id"])
        found.append({"method": method, "path": path, "body": body})
    return found


def received(graph: Graph, step: Step) -> dict[str, Any]:
    return {"calls": _calls(graph), "uploads": [_parts(u) for u in graph.standin.uploads]}


def ours(graph: Graph) -> WhatsAppCloudAdapter:
    settings = PlatformSettings(PLATFORM, extra={"phone_number_id": PHONE_ID, "graph_base_url": graph.standin.url,
                                                  "webhook_host": "127.0.0.1", "webhook_port": graph.port},
                                secrets={"WHATSAPP_CLOUD_ACCESS_TOKEN": TOKEN, "WHATSAPP_CLOUD_APP_SECRET": SECRET,
                                         "WHATSAPP_CLOUD_ALLOWED_USERS": USER,
                                         "PATH": os.environ.get("PATH", "")})
    return create(settings, None)  # ty: ignore[invalid-argument-type]


async def read_inbound(adapter: Any, graph: Graph, step: Step) -> tuple[Inbound, bytes]:
    found = translate(message(step), NAMES, METADATA, adapter.gate)
    assert found is not None
    return found, await adapter.fetch(found.media[0], 1 << 20)


async def _told(adapter: WhatsAppCloudAdapter, graph: Graph, step: Step) -> None:
    """The user's message reaches the rewrite as Meta delivers it: a signed webhook, while it listens."""
    seen: list[Inbound] = []
    arrived = asyncio.Event()

    async def sink(inbound: Inbound) -> None:
        seen.append(inbound)
        arrived.set()

    async with asyncio.TaskGroup() as group:
        listening = group.create_task(adapter.listen(sink))
        status = await asyncio.to_thread(deliver, graph.port, StandIn.payload(message(step)), SECRET)
        assert status == 200, status
        await asyncio.wait_for(arrived.wait(), 10)
        listening.cancel()   # it listens until closed; the message has been read


async def own_step(adapter: Any, graph: Graph, step: Step, files: Path) -> dict[str, Any]:
    target = ReplyTarget(RIG_CHAT)
    if step.op == "typing_after_message":
        await _told(adapter, graph, step)
        await adapter.typing(RIG_CHAT)
        return {"ok": True}
    if step.op == "approval":
        labels = {"once": "✅ Allow Once", "session": "✅ Session", "always": "✅ Always", "deny": "❌ Deny"}
        row = [Button(labels[c], f"ea:{c}:prompt-1") for c in ("once", "session", "always", "deny")]
        out = Outbound(target, texts.approval_buttons_card(step.args["command"], step.args["reason"], "5 minutes"),
                       buttons=tuple(tuple(row[i:i + 2]) for i in range(0, len(row), 2)))
        return {"ok": (await adapter.send(out)).outcome is Outcome.OK}
    raise AssertionError(step.op)


RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(USER), ChatType.DM)
RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=Graph, url=_where, main_setup=MAIN, ours=ours, chat=RIG_CHAT,
    received=received, prepare=prepare, ours_inbound=read_inbound, main_extra=main_extra, ours_step=own_step,
)
