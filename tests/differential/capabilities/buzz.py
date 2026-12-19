"""Buzz: both adapters against `tests/integration/buzz_standin.py`: its Nostr relay and its `buzz` CLI (a
wrapper script runs the stand-in's `cli`, which logs every call), one community folder per instance.

Compared: the CLI calls that carry a capability (`messages send|edit|delete`, `reactions add`,
`media get`), argv and stdin, and what each side returned. Normalised: event ids, which the stand-in
mints at random per publish (each distinct id becomes `<event N>` in order of appearance), and the
temporary file `media get -o` writes to (each side's own, deleted after), and the relay's address in a
media link (each instance's own port). Connect-time lookups
(`users get`, `channels list`, `dms list`, `messages get`, `channels members`) are left out.

Buzz has no processing reactions on either side: `main` marks a message it hands on with 👀
(`_dispatch_message`), and so does the rewrite (`BuzzAdapter._events`), which is why its
`PlatformSpec` names no `reactions`. So the `reactions` case is that mark: one DM event through
`main`'s `_handle_event` and the rewrite's `_events`. Inbound: a DM whose text links a file on our
own relay (`/media/<sha>.<ext>`, fetched with our identity by `buzz media get`), compared as the
model gets it (kind, mime, text, bytes). `main` downloads the file before it hands the message on and
marks it 👀 after; the rewrite hands it on, marks it, and the gateway fetches the file after admission;
so the calls of an inbound case are compared as a set, not in order.
"""

import asyncio
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from tests.integration.buzz_standin import ALICE, DMID, ME_KEY, TOWN, Relay, event

from capabilities.harness import DELETE, EDIT, FILES, Rig, Step, file, inbound, linked
from hermes.core.home import Home
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings
from hermes.gateway.platforms.buzz import BuzzAdapter, create
from hermes.gateway.platforms.buzz.nostr import public_key
from hermes.gateway.types import ids

PLATFORM = "buzz"
ME = public_key(ME_KEY)
SCRIPT = Path(__file__).resolve().parents[2] / "integration" / "buzz_standin.py"
COMMANDS = {"messages send", "messages edit", "messages delete", "reactions add", "media get"}
SEEN = Step("seen")

CASES = {
    "outbound:image": file("image", "photo.png"),
    "linked:image": linked("photo.png", "a photo"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "edit": EDIT,
    "delete": DELETE,
    "reactions": SEEN,
    "inbound:image": inbound("image/png", "photo.png", "what is this?"),
    "inbound:audio": inbound("audio/mpeg", "song.mp3"),
    "inbound:video": inbound("video/mp4", "clip.mp4"),
    "inbound:document": inbound("application/pdf", "report.pdf", "read it"),
}

MAIN = r'''
import asyncio, json, os
from gateway.config import PlatformConfig
from plugins.platforms.buzz.adapter import BuzzAdapter


async def make(case):
    setup = json.loads(case["url"])
    os.environ.update(setup["env"])
    adapter = BuzzAdapter(PlatformConfig(enabled=True, extra={}))
    adapter.set_authorization_check(lambda *a, **k: True)
    adapter.event = setup["event"]
    adapter.seen = []

    async def capture(event):
        adapter.seen.append(event)
    adapter.handle_message = capture
    adapter.set_message_handler(capture)   # `_dispatch_message` hands on only with a handler set
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def handled(adapter):
    await adapter._handle_event(adapter.event["tags"][0][1], adapter._channel_state[adapter.event["tags"][0][1]],
                                adapter.event)
    return adapter.seen[0]


async def inbound(adapter, case):
    return await handled(adapter)


async def custom(adapter, case):
    await handled(adapter)
    return {"ok": True}
'''


class Community:
    """A stand-in community: the relay, its folder and a `buzz` wrapper that runs the stand-in's CLI."""

    def __init__(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="buzz-standin-")
        self.folder = Path(self.tmp.name)
        self.relay = Relay(self.folder, ME)
        self.media: dict[str, str] = {}
        self.event: dict[str, Any] = event(DMID, "thanks!", event_id="e1" * 32, at=1_796_900_000)
        self._state()
        self.cli = self.folder / "buzz"
        self.cli.write_text(f"#!/bin/sh\nBUZZ_STANDIN_DIR='{self.folder}' exec {sys.executable} {SCRIPT} cli \"$@\"\n")
        self.cli.chmod(0o755)

    def _state(self) -> None:
        (self.folder / "state.json").write_text(json.dumps({
            "me": {"pubkey": ME, "display_name": "Chip"}, "people": {ALICE: "alice"},
            "channels": [{"channel_id": TOWN, "name": "town", "description": "all hands"}],
            "dms": [{"dm_id": DMID}], "media": self.media}))

    def link(self, name: str) -> str:
        """A file on this relay, as a message links it; the CLI's `media get` serves its bytes."""
        url = f"{self.relay.url}/media/{hashlib.sha256(FILES[name]).hexdigest()}{Path(name).suffix}"
        self.media[url] = FILES[name].hex()
        self._state()
        return url

    def env(self) -> dict[str, str]:
        return {"BUZZ_RELAY_URL": self.relay.url, "BUZZ_PRIVATE_KEY": ME_KEY, "BUZZ_CLI_PATH": str(self.cli),
                "BUZZ_ALLOWED_USERS": ALICE, "BUZZ_TRANSPORT": "poll", "BUZZ_POLL_INTERVAL": "60"}

    def calls(self) -> list[dict[str, Any]]:
        path = self.folder / "calls.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def close(self) -> None:
        self.relay.close()
        self.tmp.cleanup()


def prepare(standin: Community, step: Step, files: Path) -> None:
    if step.op == "inbound":
        text = f"{step.args['text']} ![file]({standin.link(step.args['name'])})".strip()
        standin.event = event(DMID, text, event_id="e2" * 32, at=1_796_900_000)


_HEX64 = re.compile(r"\b[0-9a-f]{64}\b")


def received(standin: Community, step: Step) -> list[dict[str, Any]]:
    names: dict[str, str] = {}

    def plain(text: str) -> str:
        return _HEX64.sub(lambda m: names.setdefault(m.group(0), f"<event {len(names) + 1}>")
                          if "/media/" not in text else m.group(0), text)

    out = []
    for call in standin.calls():
        argv = list(call["argv"])
        if " ".join(argv[:2]) not in COMMANDS:
            continue
        if "-o" in argv:
            argv[argv.index("-o") + 1] = "<temporary file>"
        out.append({"argv": [plain(a).replace(standin.relay.url, "<relay>") for a in argv], "stdin": call["stdin"]})
    if step.op == "inbound":   # `main` fetches before handing on, the rewrite after admission: compared unordered
        out.sort(key=json.dumps)
    return out


def ours(standin: Community) -> BuzzAdapter:
    settings = PlatformSettings(PLATFORM, secrets=standin.env())
    return create(settings, Home.at(standin.folder / "home"))


async def _handled(adapter: Any, standin: Community) -> list[Inbound]:
    got: list[Inbound] = []

    async def sink(found: Inbound) -> None:
        got.append(found)

    await adapter._events(DMID, [standin.event], sink)
    await asyncio.gather(*adapter._tasks)   # the 👀 mark is set after the message is handed on
    return got


async def ours_step(adapter: Any, standin: Community, step: Step, files: Path) -> dict[str, Any]:
    await _handled(adapter, standin)
    return {"ok": True}


async def read_inbound(adapter: Any, standin: Community, step: Step) -> tuple[Inbound, bytes]:
    found = (await _handled(adapter, standin))[0]
    return found, await adapter.fetch(found.media[0], 1 << 20)


RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=Community,
    url=lambda s: json.dumps({"env": s.env(), "event": s.event}), main_setup=MAIN, ours=ours,
    chat=ChatRef(PLATFORM, ids.chat_id(DMID), ChatType.DM), received=received, prepare=prepare,
    ours_inbound=read_inbound, ours_step=ours_step,
)
