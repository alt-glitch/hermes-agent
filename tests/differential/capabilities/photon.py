"""Photon: both adapters against `tests/integration/photon_standin.py`, the sidecar's loopback API, run as
its own process on a free port with a fixed token. Both adapters are told the sidecar is already
running (`PHOTON_SIDECAR_AUTOSTART=false`, as a user who runs it themselves sets), so neither starts
or stops it; reactions are on (`PHOTON_REACTIONS=true`, off by default on both).

Compared: every call the sidecar recorded while the case ran (path and JSON body; the `GET /inbound`
stream each side opens is left out) and what each side returned. Message ids are minted by the
stand-in's counter, the same on both sides' fresh instances. Inbound: one event with the file's bytes
inline, streamed by the sidecar to `main`'s inbound loop (connect opens it) and to the rewrite's
`listen`; compared as the model gets it (kind, mime, text, bytes). A reaction case reacts to a text
message streamed the same way: `main`'s processing hooks against the rewrite's `react` calls.
"""

import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from capabilities.harness import FILES, REACT, TYPING, Rig, Step, downloaded, file, inbound, linked
from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings
from hermes.gateway.platforms.photon import PhotonAdapter, create
from hermes.gateway.types import ids

PLATFORM = "photon"
TOKEN = "photon-standin-token"
ALICE = "+15550001111"
SPACE = f"any;-;{ALICE}"
SCRIPT = Path(__file__).resolve().parents[2] / "integration" / "photon_standin.py"
SECRETS = {"PHOTON_PROJECT_ID": "proj-1", "PHOTON_PROJECT_SECRET": "secret-1", "PHOTON_SIDECAR_TOKEN": TOKEN,
           "PHOTON_SIDECAR_AUTOSTART": "false", "PHOTON_REACTIONS": "true"}

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "typing": TYPING,
    "reactions": REACT,
    "inbound:image": inbound("image/png", "photo.png"),
    "inbound:voice": Step("inbound", {"mime": "audio/x-caf", "name": "voice.ogg", "type": "voice"}),
    "inbound:audio": inbound("audio/mpeg", "song.mp3"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf"),
}

MAIN = r'''
import asyncio, os
from gateway.config import PlatformConfig
from gateway.platforms.base import ProcessingOutcome
from plugins.platforms.photon.adapter import PhotonAdapter


async def make(case):
    os.environ.update(case["secrets"])
    adapter = PhotonAdapter(PlatformConfig(enabled=True, extra={"sidecar_port": int(case["url"])}))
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


async def react(adapter, case):
    event = await asyncio.wait_for(adapter.seen, 30)
    await adapter.on_processing_start(event)
    await adapter.on_processing_complete(event, ProcessingOutcome.SUCCESS)


async def inbound(adapter, case):
    return await asyncio.wait_for(adapter.seen, 30)
'''


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Sidecar:
    """`photon_standin.py` as the sidecar process, in its own folder, until `close`."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="photon-standin-")
        self.folder = Path(self.tmp.name)
        self.port = _free_port()
        env = {**os.environ, "PHOTON_STANDIN_DIR": str(self.folder), "PHOTON_SIDECAR_TOKEN": TOKEN,
               "PHOTON_SIDECAR_PORT": str(self.port)}
        self.proc = subprocess.Popen([sys.executable, str(SCRIPT)], env=env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True)
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            if "listening" in line:
                break
        else:
            raise AssertionError(f"the Photon stand-in exited with {self.proc.wait()}")

    def push(self, event: dict[str, Any]) -> None:
        (self.folder / "inbox" / "001.json").write_text(json.dumps(event))

    def calls(self) -> list[dict[str, Any]]:
        path = self.folder / "calls.jsonl"
        lines = path.read_text().splitlines() if path.exists() else []
        return [call for call in map(json.loads, lines) if call["path"] != "GET /inbound"]

    def close(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.tmp.cleanup()


def event(step: Step) -> dict[str, Any]:
    content: dict[str, Any] = {"type": "text", "text": "thanks!"}
    if step.op == "inbound":
        name = step.args["name"]
        content = {"type": step.args.get("type", "attachment"), "name": name, "mimeType": step.args["mime"],
                   "data": base64.b64encode(FILES[name]).decode()}
    return {"messageId": "msg-in-1", "space": {"id": SPACE, "type": "dm", "phone": ALICE}, "sender": {"id": ALICE},
            "content": content, "timestamp": "2026-12-11T10:00:00.000Z"}


def prepare(standin: Sidecar, step: Step, files: Path) -> None:
    if step.op in ("inbound", "react"):
        standin.push(event(step))


def received(standin: Sidecar, step: Step) -> list[dict[str, Any]]:
    if step.op == "linked":
        return [downloaded(_declared(call), step) for call in standin.calls()]
    return standin.calls()


def _declared(call: dict[str, Any]) -> dict[str, Any]:
    """`main` declares a downloaded picture's type from its cache name (`img_<hex>.jpg`: `image/jpeg`
    for the PNG the case serves); the rewrite from the bytes. Asserted: `main`'s JPEG label on a file of
    its image cache reads as the served PNG's type."""
    body = call.get("body")
    if isinstance(body, dict) and body.get("mimeType") == "image/jpeg" and \
            str(body.get("path", "")).endswith(".jpg") and "/cache/images/img_" in str(body.get("path")):
        return {**call, "body": {**body, "mimeType": "image/png"}}
    return call


def ours(standin: Sidecar) -> PhotonAdapter:
    settings = PlatformSettings(PLATFORM, extra={"sidecar_port": standin.port}, secrets=SECRETS)
    return create(settings, Home.at(standin.folder / "home"))


async def _first(adapter: PhotonAdapter) -> Inbound:
    got: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(found: Inbound) -> None:
        if not got.done():
            got.set_result(found)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        return await asyncio.wait_for(got, 30)
    finally:
        listening.cancel()


async def seen(adapter: Any, standin: Sidecar) -> Inbound:
    return await _first(adapter)


async def read_inbound(adapter: Any, standin: Sidecar, step: Step) -> tuple[Inbound, bytes]:
    found = await _first(adapter)
    return found, await adapter.fetch(found.media[0], 1 << 20)


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=Sidecar, url=lambda s: str(s.port), main_setup=MAIN, ours=ours,
    chat=ChatRef(PLATFORM, ids.chat_id(SPACE), ChatType.DM), received=received, prepare=prepare,
    ours_inbound=read_inbound, ours_seen=seen, main_extra=lambda step: {"secrets": SECRETS},
)
