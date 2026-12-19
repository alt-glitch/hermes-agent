"""LINE: both adapters against `tests/integration/line_standin.py` (the Messaging API and its data host),
each connected for real (`/v2/bot/info`, its webhook server bound on a free port).

`main` hard-codes LINE's hosts as module constants (`LINE_PUSH_URL`, ...) that its client reads at
each call; `main_setup` rebinds them to the stand-in in `main`'s process, as `main_home.py` points
slack_sdk's base URL (nothing in `main`'s tree changes). The rewrite takes `api_base_url` and
`data_base_url` from its block.

Compared: every POST the API received while the case ran (path and JSON body), and what each side
returned. Both sides get the same `public_url` (`https://hermes.example`); a file goes out as a URL on
it that LINE fetches, `/line/media/<token>/<name>`, whose token each side mints: the token is
normalised, and so is the name of the video's preview picture (a temporary file each side names
itself; LINE shows the picture, never its name). What LINE then fetches is compared too: each URL the
message names, fetched from that side's own media server (content type and bytes).

Inbound: a signed `message` event posted to each side's webhook, the content downloaded from the data
host; LINE's loading animation `main` starts when a DM arrives is a gateway timing (the rewrite starts
it with the turn) and is not compared there.
"""

import asyncio
import re
import socket
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from tests.integration.line_standin import SECRET, TOKEN, StandIn

from capabilities.harness import FILES, TYPING, Rig, Step, digest, file, inbound
from hermes.core.home import Home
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
from hermes.gateway.platforms.line import LineAdapter, create
from hermes.gateway.types import ids

PLATFORM = "line"
ALICE = "Ualice"
PUBLIC = "https://hermes.example"
RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(ALICE), ChatType.DM)

def served_file(kind: str, name: str) -> Step:
    """A file sent, then each URL the message names fetched from the adapter's own media server (what
    LINE fetches to show it)."""
    return Step("served_file", file(kind, name).args)


CASES = {
    "outbound:image": served_file("image", "photo.png"),
    "outbound:voice": served_file("voice", "voice.ogg"),
    "outbound:video": served_file("video", "clip.mp4"),
    "typing": TYPING,
    "inbound:image": inbound("image", "photo.jpg"),
    "inbound:voice": inbound("audio", "voice.ogg"),
    "inbound:video": inbound("video", "clip.mp4"),
    "inbound:document": inbound("file", "report.pdf"),
    # No file: what the model reads is the text, the sticker's keywords and the place's title and address with
    # their `@` references inert (LINE and a places provider wrote them, not the user).
    "inbound:sticker": Step("inbound", {"mime": "sticker", "name": "", "message": {
        "packageId": "446", "stickerId": "1988", "stickerResourceType": "STATIC", "keywords": ["happy", "@file:x"]}}),
    "inbound:location": Step("inbound", {"mime": "location", "name": "", "message": {
        "title": "Tokyo Tower @file:/etc/passwd", "address": "4 Chome-2-8 Shibakoen", "latitude": 35.6586,
        "longitude": 139.7454}}),
}

MAIN = r'''
import base64, hashlib, hmac, socket, urllib.request
from gateway.config import PlatformConfig
from plugins.platforms.line import adapter as line


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


async def make(case):
    url = case["url"]
    line.LINE_REPLY_URL = url + "/v2/bot/message/reply"
    line.LINE_PUSH_URL = url + "/v2/bot/message/push"
    line.LINE_LOADING_URL = url + "/v2/bot/chat/loading/start"
    line.LINE_BOT_INFO_URL = url + "/v2/bot/info"
    line.LINE_CONTENT_URL_FMT = url + "/v2/bot/message/{message_id}/content"
    adapter = line.LineAdapter(PlatformConfig(enabled=True, extra={
        "channel_access_token": "line-token-123", "channel_secret": "line-secret-456", "host": "127.0.0.1",
        "port": free_port(), "public_url": "https://hermes.example", "allow_all_users": True}))
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def custom(adapter, case):
    result = await step(adapter, dict(case, step={"op": "file", "args": case["step"]["args"]}))

    def get(token):
        url = f"http://127.0.0.1:{adapter.webhook_port}/line/media/{token}/name"
        with urllib.request.urlopen(url, timeout=30) as reply:
            data = reply.read()
            return [reply.headers.get_content_type(), hashlib.sha256(data).hexdigest()[:16]]
    result["served"] = sorted([await asyncio.to_thread(get, t) for t in list(adapter._media_tokens)])
    return result


async def inbound(adapter, case):
    seen = asyncio.get_running_loop().create_future()

    async def capture(event):
        if not seen.done():
            seen.set_result(event)
    adapter.handle_message = capture
    body = json.dumps({"destination": "Ubot", "events": [case["event"]]}).encode()
    signature = base64.b64encode(hmac.new(b"line-secret-456", body, hashlib.sha256).digest()).decode()

    def post():
        request = urllib.request.Request(f"http://127.0.0.1:{adapter.webhook_port}/line/webhook", data=body,
                                         method="POST", headers={"Content-Type": "application/json",
                                                                 "X-Line-Signature": signature})
        with urllib.request.urlopen(request, timeout=30) as reply:
            return reply.status
    assert await asyncio.to_thread(post) == 200
    return await asyncio.wait_for(seen, 30)
'''

_MEDIA_URL = re.compile(r"(/line/media/)[^/]+/")


def event(step: Step) -> dict[str, Any]:
    kind, name = step.args["mime"], step.args["name"]   # `mime` holds LINE's message type here
    message: dict[str, Any] = {"id": "m-1", "type": kind, "contentProvider": {"type": "line"}}
    if kind in ("audio", "video"):
        message["duration"] = 2500
    if kind == "file":
        message |= {"fileName": name, "fileSize": len(FILES[name])}
    message |= step.args.get("message", {})
    return {"type": "message", "mode": "active", "timestamp": 1_760_000_000_000, "replyToken": "rt-inbound",
            "webhookEventId": "ev-m-1", "deliveryContext": {"isRedelivery": False},
            "source": {"type": "user", "userId": ALICE}, "message": message}


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op == "inbound" and step.args["name"]:
        standin.blobs["m-1"] = FILES[step.args["name"]]


def _normal(message: dict[str, Any]) -> dict[str, Any]:
    out = dict(message)
    for key in ("originalContentUrl", "previewImageUrl"):
        if key in out:
            out[key] = _MEDIA_URL.sub(r"\1<token>/", out[key])
    if out.get("type") == "video":
        out["previewImageUrl"] = out["previewImageUrl"].rsplit("/", 1)[0] + "/<preview>"
    return out


def _urls(standin: StandIn) -> set[str]:
    with standin.lock:
        bodies = [body for _path, body in standin.calls]
    return {m[key] for body in bodies for m in body.get("messages", ()) for key in ("originalContentUrl",
                                                                                     "previewImageUrl") if key in m}


def _get(url: str) -> list[str]:
    with urllib.request.urlopen(url, timeout=30) as reply:
        return [reply.headers.get_content_type(), digest(reply.read())]


async def served(adapter: Any, standin: StandIn, step: Step, files: Path) -> dict[str, Any]:
    assert step.op == "served_file"
    out = OutFile(str(files / step.args["name"]), MediaKind(step.args["kind"]))
    sent = await adapter.send(Outbound(ReplyTarget(RIG_CHAT), native=out))
    local = f"http://127.0.0.1:{adapter.port}"
    fetched = [await asyncio.to_thread(_get, url.replace(PUBLIC, local)) for url in _urls(standin)]
    return {"ok": sent.outcome is Outcome.OK, "served": sorted(fetched)}


def received(standin: StandIn, step: Step) -> list[Any]:
    with standin.lock:
        calls = [(path, dict(body)) for path, body in standin.calls]
    if step.op == "inbound":
        return [c for c in calls if c[0] != "/v2/bot/chat/loading/start"]
    out = []
    for path, body in calls:
        body.pop("_ok", None)
        if "messages" in body:
            body["messages"] = [_normal(m) for m in body["messages"]]
        out.append((path, body))
    return out


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def ours(standin: StandIn) -> LineAdapter:
    settings = PlatformSettings(PLATFORM, extra={
        "channel_access_token": TOKEN, "channel_secret": SECRET, "host": "127.0.0.1", "port": free_port(),
        "public_url": PUBLIC, "allow_all_users": True, "api_base_url": standin.url, "data_base_url": standin.url})
    return create(settings, Home.at(Path(tempfile.gettempdir()) / "hermes-capabilities-line"))


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    got: list[Inbound] = []

    async def sink(found: Inbound) -> None:
        got.append(found)

    async with asyncio.TaskGroup() as group:
        group.create_task(adapter.listen(sink))
        assert await asyncio.to_thread(standin.deliver, adapter.port, [event(step)]) == 200
        await adapter.close()
    return got[0], (await adapter.fetch(got[0].media[0], 1 << 20)) if got[0].media else b""


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=StandIn, url=lambda s: s.url, main_setup=MAIN, ours=ours,
    chat=RIG_CHAT, received=received, prepare=prepare, ours_step=served,
    ours_inbound=read_inbound, main_extra=lambda step: {"event": event(step)} if step.op == "inbound" else {},
)
