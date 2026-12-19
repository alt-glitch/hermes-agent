"""Matrix: both adapters on mautrix against `tests/integration/matrix_standin.py` (a client-server API homeserver).

`main`'s adapter is connected for real (access token, its initial sync, then its `/sync` loop), with
`homeserver` pointed at the stand-in; mautrix comes from the site `main_home.py` installs at `main`'s pin.
The rewrite is given `MATRIX_HOMESERVER`. One DM room with Alice; a message of hers arrives once each side
is long-polling (`say_later`: both drop what their first, full sync shows), through `main`'s sync handler
and the rewrite's `listen`.

Compared: every write the homeserver received while the case ran (`PUT .../send/<type>` with its content,
`PUT .../typing` with its body, `.../redact/<event>`; the transaction id in the path is minted by each
client and left out), the media uploaded (file name and a digest of the bytes), and the media downloaded.
Event ids and `mxc://` URIs come from the stand-in's counter, the same on both sides' fresh instances, so
they are compared as they are. The rewrite clears the typing notice once a text message lands (`main`'s
gateway does it after the turn), so `PUT typing` is compared in the `typing` case only. Inbound: one
message with one file, compared on media kind, mime, the text the model reads and the file's bytes.

`reactions` is the whole lifecycle each gateway runs on the user's message: 👀, then ✅ with the 👀
redacted five seconds later (both sides do it in the background; the case waits for the redaction to
reach the homeserver, `main`'s own task on its side).

Kept out (`PENDING`): see the notes there.
"""

import asyncio
import contextlib
import hashlib
import tempfile
from pathlib import Path
from typing import Any

from tests.integration.matrix_standin import BOT, TOKEN, StandIn

from capabilities.harness import EDIT, FILES, TYPING, Rig, Step, approval, file, inbound, linked, pictures
from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings, ReplyTarget
from hermes.gateway.platforms import BY_NAME
from hermes.gateway.platforms.matrix import MatrixAdapter, create
from hermes.gateway.types import Outcome, ids

PLATFORM = "matrix"
ROOM, ALICE = "!dm:local", "@alice:local"
FROM_ALICE = "mxc://local/from-alice-"
COMMAND, REASON = "rm -rf /tmp/build-cache", "recursive delete"

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:pictures": pictures(("photo.png", "a chart"), ("dance.gif", ""), "photo.jpg", ("photo.jpg", "a cat")),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "edit": EDIT,
    "typing": TYPING,
    "reactions": Step("lifecycle"),
    "inbound:image": inbound("image/png", "photo.png", "look at this"),
    "inbound:voice": inbound("audio/ogg", "voice.ogg"),
    "inbound:audio": inbound("audio/mpeg", "song.mp3"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf"),
    "buttons": Step("approval"),
}
PENDING: dict[str, Step] = {}

MAIN = r'''
import asyncio, os, sys
sys.path.append("/home/dev/workspaces/_refs/tmp/gateway/mainhome/site")
os.environ.update({"MATRIX_REQUIRE_MENTION": "false", "MATRIX_ALLOWED_USERS": "@alice:local"})
from gateway.config import PlatformConfig
from gateway.platforms.base import ProcessingOutcome
from plugins.platforms.matrix.adapter import MatrixAdapter


async def make(case):
    adapter = MatrixAdapter(PlatformConfig(enabled=True, token="syt_good", extra={
        "homeserver": case["url"], "user_id": "@hermes:local"}))
    adapter.set_authorization_check(lambda *a, **k: True)
    adapter.seen = asyncio.get_running_loop().create_future()

    async def capture(event):
        if not adapter.seen.done():
            adapter.seen.set_result(event)
    adapter.handle_message = capture
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def inbound(adapter, case):
    return await asyncio.wait_for(adapter.seen, 30)


async def custom(adapter, case):
    op = case["step"]["op"]
    if op == "lifecycle":
        event = await asyncio.wait_for(adapter.seen, 30)
        await adapter.on_processing_start(event)
        await adapter.on_processing_complete(event, ProcessingOutcome.SUCCESS)
        await asyncio.gather(*list(adapter._reaction_redaction_tasks))
        return {"ok": True}
    if op == "approval":
        result = await adapter.send_exec_approval(case["chat"], COMMAND, "agent:main:matrix:dm:" + case["chat"],
                                                  description=REASON)
        return {"ok": result.success}
    raise AssertionError(op)
'''.replace("COMMAND", repr(COMMAND)).replace("REASON", repr(REASON))


class Homeserver(StandIn):
    """The stand-in with Alice's DM room, and a home directory for the rewrite's adapter (its pairing
    store, threads file and sync cursor), removed with it."""

    def __init__(self) -> None:
        super().__init__()
        self.room(ROOM, {ALICE: "Alice"})
        self.direct = {ALICE: [ROOM]}
        self.home = tempfile.TemporaryDirectory(prefix="hermes-capabilities-matrix-")

    def close(self) -> None:
        super().close()
        self.home.cleanup()


def prepare(standin: Homeserver, step: Step, files: Path) -> None:
    if step.op == "lifecycle":
        standin.say_later(ROOM, ALICE, "thanks!")
    elif step.op == "inbound":
        args = step.args
        data = FILES[args["name"]]
        uri = f"{FROM_ALICE}{list(CASES.values()).index(step)}"
        standin.media[uri] = (data, args["name"])
        kind = args["mime"].split("/")[0]
        msgtype = {"image": "m.image", "audio": "m.audio", "video": "m.video"}.get(kind, "m.file")
        content: dict[str, Any] = {"url": uri, "info": {"mimetype": args["mime"], "size": len(data)}}
        if args["name"] == "voice.ogg":
            content["org.matrix.msc3245.voice"] = {}
        standin.later.append((ROOM, {"type": "m.room.message", "sender": ALICE, "content": {
            "msgtype": msgtype, "body": args["text"] or args["name"], **content}}))


def _write(method: str, path: str, body: Any, typing: bool) -> dict[str, Any] | None:
    parts = path.split("/")
    if method == "PUT" and "/send/" in path:
        return {"room": parts[5], "send": parts[7], "content": body}
    if method == "PUT" and "/typing/" in path:
        return {"room": parts[5], "typing": body} if typing else None
    if "/redact/" in path:
        return {"room": parts[5], "redact": parts[7]}
    return None


def received(standin: Homeserver, step: Step) -> dict[str, Any]:
    with standin.lock:
        calls = list(standin.calls)
        media = {uri: {"name": name, "digest": hashlib.sha256(data).hexdigest()[:16]}
                 for uri, (data, name) in standin.media.items() if not uri.startswith(FROM_ALICE)}
    writes = [w for method, path, body in calls if (w := _write(method, path, body, step.op == "typing"))]
    downloads = [path for method, path, _ in calls if "/media/download/" in path or "/media/v3/download/" in path]
    return {"writes": writes, "uploads": media, "downloads": downloads}


def ours(standin: Homeserver) -> MatrixAdapter:
    settings = PlatformSettings(PLATFORM, secrets={"MATRIX_HOMESERVER": standin.url, "MATRIX_ACCESS_TOKEN": TOKEN,
                                                   "MATRIX_USER_ID": BOT, "MATRIX_REQUIRE_MENTION": "false",
                                                   "MATRIX_ALLOWED_USERS": ALICE})
    return create(settings, Home.at(standin.home.name))


async def _first(adapter: Any) -> Inbound:
    seen: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(inbound: Inbound) -> None:
        if not seen.done():
            seen.set_result(inbound)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        return await asyncio.wait_for(seen, 30)
    finally:
        listening.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listening


async def read_inbound(adapter: Any, standin: Homeserver, step: Step) -> tuple[Inbound, bytes]:
    found = await _first(adapter)
    return found, await adapter.fetch(found.media[0], 1 << 20)


def _redacted(standin: Homeserver) -> bool:
    with standin.lock:
        return any("/redact/" in path for _, path, _ in standin.calls)


async def step_ours(adapter: Any, standin: Homeserver, step: Step, files: Path) -> dict[str, Any]:
    match step.op:
        case "lifecycle":
            seen = await _first(adapter)
            working, done, _failed = BY_NAME[PLATFORM].reactions or ("", "", "")
            await adapter.react(seen.chat, seen.message_id, working)
            await adapter.react(seen.chat, seen.message_id, done)
            await asyncio.to_thread(standin.wait, lambda: _redacted(standin), 15)
            return {"ok": True}
        case "approval":
            result = await adapter.send(approval(ReplyTarget(RIG_CHAT), step.args.get("command", COMMAND), REASON))
            return {"ok": result.outcome is Outcome.OK}
    raise AssertionError(step.op)


RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(ROOM), ChatType.DM)
RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=Homeserver, url=lambda s: s.url, main_setup=MAIN, ours=ours,
    chat=RIG_CHAT, received=received, prepare=prepare,
    ours_inbound=read_inbound, ours_step=step_ours,
)
