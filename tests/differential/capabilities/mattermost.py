"""Mattermost: both adapters against `tests/integration/mattermost_standin.py` (REST API v4 and the WebSocket).

Compared: every REST call the server received while the case ran (method, path, JSON or form fields), the
files uploaded with `POST /files` (name, content type, bytes), and what each side returned. Post and file
ids are minted by the stand-in's counter, the same on both sides' fresh instances, so they are compared
as they are. Inbound: one `posted` event with one file, through `main`'s `_handle_ws_event` and the
rewrite's reader (`MattermostAdapter._posted`), then the file as each side downloads it.

`main`'s background WebSocket loop dials the REST port (its socket URL is derived from the server URL;
the stand-in serves the socket on its own port) and retries; its `GET /websocket` is left out.
"""

import json
from pathlib import Path
from typing import Any

from tests.integration.mattermost_standin import ALICE_ID, DM, StandIn

from capabilities.harness import EDIT, FILES, TYPING, Rig, Step, digest, file, inbound, linked, pictures
from hermes.core.secret import Secret
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings
from hermes.gateway.platforms.mattermost import MattermostAdapter, create
from hermes.gateway.types import ids

PLATFORM = "mattermost"
TOKEN = "mm-token"
FILE_ID = "f" * 26
POST_ID = "p" * 26

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:pictures": pictures(("photo.png", "a chart"), ("dance.gif", ""), "photo.jpg", ("photo.jpg", "a cat")),
    "outbound:pictures:seven": pictures(*[("photo.png", f"chart {n}") for n in range(7)]),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "edit": EDIT,
    "typing": TYPING,
    "inbound:image": inbound("image/png", "photo.png", "look at this"),
    "inbound:voice": inbound("audio/ogg", "voice.ogg"),
    "inbound:document": inbound("application/pdf", "report.pdf", "the report"),
}

MAIN = r'''
from gateway.config import PlatformConfig
from plugins.platforms.mattermost.adapter import MattermostAdapter


async def make(case):
    adapter = MattermostAdapter(PlatformConfig(enabled=True, token="mm-token", extra={"url": case["url"]}))
    adapter.set_authorization_check(lambda *a, **k: True)
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def inbound(adapter, case):
    seen = []

    async def capture(event):
        seen.append(event)
    adapter.handle_message = capture
    await adapter._handle_ws_event(case["event"])
    return seen[0]
'''


def event(step: Step) -> dict[str, Any]:
    post = {"id": POST_ID, "create_at": 1_796_900_000_000, "user_id": ALICE_ID, "channel_id": DM, "root_id": "",
            "message": step.args.get("text", ""), "type": "", "props": {}, "file_ids": [FILE_ID]}
    return {"event": "posted", "seq": 7, "data": {"channel_type": "D", "sender_name": "@alice",
                                                  "post": json.dumps(post)}}


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    if step.op == "inbound":
        standin.files[FILE_ID] = (step.args["name"], FILES[step.args["name"]], step.args["mime"])


def received(standin: StandIn, step: Step) -> dict[str, Any]:
    with standin.lock:
        calls = [[method, path, body] for method, path, body in standin.calls if path != "/websocket"]
        uploads = [[name, kind, digest(data)] for file_id, (name, data, kind) in standin.files.items()
                   if file_id != FILE_ID]
    return {"calls": calls, "uploads": uploads}


def ours(standin: StandIn) -> MattermostAdapter:
    settings = PlatformSettings(PLATFORM, token=Secret(TOKEN), extra={"url": standin.url,
                                                                     "websocket_url": standin.ws_url})
    return create(settings, None)  # ty: ignore[invalid-argument-type]


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    found = await adapter._posted(event(step))
    assert found is not None
    return found, await adapter.fetch(found.media[0], 1 << 20)


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=lambda: StandIn(TOKEN), url=lambda s: s.url, main_setup=MAIN,
    ours=ours, chat=ChatRef(PLATFORM, ids.chat_id(DM), ChatType.DM), received=received, prepare=prepare,
    ours_inbound=read_inbound, main_extra=lambda step: {"event": event(step)} if step.op == "inbound" else {},
)
