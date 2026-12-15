"""Discord: both adapters on discord.py against `tests/integration/discord_standin.py` (REST and the Gateway).

`main`'s adapter (discord.py 2.7.1 from the site `test_platform_discord_vs_main.py` uses, `SITE`) is
connected for real, with discord.py's `Route.BASE` and `DiscordWebSocket.DEFAULT_GATEWAY` pointed at the
stand-in inside `main`'s process (discord.py has no setting for them; `main`'s tree is untouched). The
rewrite's adapter is given the stand-in as `api_url`. A user's message reaches each side over the Gateway:
the stand-in's `POST /__say` (or `say`) dispatches Alice's MESSAGE_CREATE, read by `main`'s handler (its
`handle_message`, captured) and the rewrite's `listen`.

Compared: every write the bot made to a channel (POST/PATCH/PUT/DELETE under `/channels/`: messages, edits,
deletes, typing, reactions; connect's lookups and command sync are not a capability), each with its JSON
body, and for a message with files the attachment as the stand-in stored it (file name, content type, a
digest of the bytes). Normalised: message ids the stand-in mints (named in order of first use), the
`nonce`/`enforce_nonce` the rewrite sets to settle a lost write (Discord shows nothing of it), the fields
discord.py writes on every new message at the value Discord takes when they are absent (`DEFAULTS`), and repeated
typing calls in a row (`main`'s typing loop posts again every few seconds while a turn runs; the indicator
is one). Inbound: the media kind, the mime type, the text the model reads, and the file's bytes (`main`'s
cached file, the rewrite's `fetch`).

Kept out (`PENDING`): `threads` and `buttons`, see there.

Different on purpose, and asserted: a picture the reply links is downloaded and attached on both sides;
`main` names it `image_<n>.<ext>` (its place in the reply's batch), the rewrite by the URL's file name
(`main`'s Matrix and Mattermost rule, one rule for every platform). `received` reads `main`'s batch name
on a `linked` case as the URL's file name.
"""

import asyncio
import base64
import contextlib
import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from tests.integration.discord_standin import DM, StandIn

from capabilities.harness import DELETE, EDIT, FILES, REACT, TYPING, Rig, Step, approval, file, linked
from hermes.core.secret import Secret
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings, ReplyTarget
from hermes.gateway.platforms.discord import DiscordAdapter, create
from hermes.gateway.types import Outcome, ids

PLATFORM = "discord"
TOKEN = "main-token"
SITE = "/home/dev/workspaces/_refs/tmp/platforms/discord/site"
GATES = {"DISCORD_ALLOWED_USERS": "111,222", "DISCORD_HISTORY_BACKFILL": "false", "DISCORD_COMMAND_SYNC_POLICY": "off",
         "HERMES_DISCORD_TEXT_BATCH_DELAY_SECONDS": "0"}
COMMAND, REASON = "rm -rf /tmp/build-cache", "recursive delete"
SPEECH = "speech.ogg"   # a real Ogg/Opus file (`prepare`): both sides send it as a native voice message
WAVEFORM = base64.b64encode(bytes([128] * 256)).decode()
# A new message's fields discord.py always writes, at the value Discord takes when the field is absent.
DEFAULTS: dict[str, Any] = {"content": None, "components": [], "tts": False, "embeds": [], "sticker_ids": []}


def said(mime: str, name: str, text: str = "", *, flags: int = 0, **extra: Any) -> Step:
    """Alice's DM carrying one attachment."""
    attachment = {"name": name, "content_type": mime, "data_b64": base64.b64encode(FILES[name]).decode(), **extra}
    return Step("inbound", {"spec": {"text": text, "channel": DM, "flags": flags, "attachment": attachment}})


CASES = {
    "outbound:image": file("image", "photo.png"),
    "outbound:voice": file("voice", SPEECH),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "outbound:animation": linked("dance.gif", "a dance"),
    "edit": EDIT,
    "delete": DELETE,
    "typing": TYPING,
    "reactions": REACT,
    "inbound:image": said("image/png", "photo.png", "look at this"),
    "inbound:voice": said("audio/ogg", "voice.ogg", flags=1 << 13, duration_secs=1.5, waveform=WAVEFORM),
    "inbound:audio": said("audio/mpeg", "song.mp3", "a song"),
    "inbound:video": said("video/mp4", "clip.mp4"),
    "inbound:document": said("application/pdf", "report.pdf", "the report"),
    "buttons": Step("approval"),
}
# Not compared as equal, with the reason (the plan's notes):
PENDING = {
    # `main`'s row is `create_handoff_thread`: a thread opened for a session handed off from the CLI. The
    # rewrite has no handoff; its threads are auto-threads opened at the first write to a mention in a
    # channel, which is another action (`main`'s `_auto_create_thread`), so nothing here proves the row.
    "threads": Step("handoff"),
}

MAIN = r'''
import asyncio, json, os, sys, urllib.request
os.environ.update(GATES)
os.environ["HERMES_GATEWAY_LOCK_DIR"] = os.path.join(os.environ["HERMES_HOME"], "locks")
sys.path.insert(0, SITE)
import discord.gateway, discord.http, yarl
from gateway.config import PlatformConfig
from gateway.platforms.base import ProcessingOutcome
from plugins.platforms.discord.adapter import DiscordAdapter


async def make(case):
    api, ws = case["url"].split("#")
    discord.http.Route.BASE = api + "/api/v10"
    discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY = yarl.URL(ws)   # never the real Discord
    adapter = DiscordAdapter(PlatformConfig(enabled=True, token=TOKEN, extra={"slash_commands": False}))
    adapter.seen = asyncio.Queue()

    async def capture(event):
        await adapter.seen.put(event)
    adapter.handle_message = capture
    assert await adapter.connect()
    return adapter


async def close(adapter):
    await adapter.disconnect()


async def say(adapter, case, spec):
    api = case["url"].split("#")[0]
    request = urllib.request.Request(api + "/__say", data=json.dumps(spec).encode(), method="POST")
    await asyncio.to_thread(lambda: urllib.request.urlopen(request, timeout=10).read())
    return await asyncio.wait_for(adapter.seen.get(), 30)


async def react(adapter, case):
    event = await say(adapter, case, {"text": "thanks!"})
    await adapter.on_processing_start(event)
    await adapter.on_processing_complete(event, ProcessingOutcome.SUCCESS)


async def inbound(adapter, case):
    return await say(adapter, case, case["step"]["args"]["spec"])


async def custom(adapter, case):
    assert case["step"]["op"] == "approval"
    result = await adapter.send_exec_approval(case["chat"], case["command"], "agent:main:discord:dm:" + case["chat"],
                                              description=case["reason"])
    return {"ok": result.success}
'''.replace("GATES", repr(GATES)).replace("SITE", repr(SITE)).replace("TOKEN", repr(TOKEN))


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    speech = files / SPEECH
    if step.op == "file" and not speech.exists():
        ffmpeg = shutil.which("ffmpeg")
        assert ffmpeg is not None, "ffmpeg makes the voice file"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                        "-c:a", "libopus", "-b:a", "48k", str(speech)], check=True, timeout=60)


def _ids(text: str, names: dict[str, str]) -> str:
    return re.sub(r"\d{15,}", lambda m: names.setdefault(m.group(0), f"<m{len(names) + 1}>"), text)


def _ids_str(attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """An attachment's index as Discord reads it: `0` and `"0"` name the same part."""
    return [{**a, "id": str(a["id"])} if "id" in a else a for a in attachments]


def received(standin: StandIn, step: Step) -> list[dict[str, Any]]:
    with standin.lock:
        calls = list(standin.calls)
        bots = {m["id"]: m for items in standin.messages.values() for m in items if m["author"]["id"] == "900"}
        files = dict(standin.files)
    names: dict[str, str] = {}
    out: list[dict[str, Any]] = []
    sent = iter(sorted(bots.values(), key=lambda m: int(m["id"])))
    for method, path, body in calls:
        if method == "GET" or not path.startswith("/channels/"):
            continue
        entry: dict[str, Any] = {"call": f"{method} {_ids(path, names)}"}
        if isinstance(body, dict):
            unset = DEFAULTS if method == "POST" else {"tts": False}
            entry["body"] = {k: _ids_str(v) if k == "attachments" else v for k, v in body.items()
                             if k not in ("nonce", "enforce_nonce") and unset.get(k, ...) != v}
            if not entry["body"].get("content"):   # mentions are parsed from the text: none, nothing to govern
                entry["body"].pop("allowed_mentions", None)
        if method == "POST" and path.endswith("/messages"):
            message = next(sent, None)
            if message is not None:
                _ids(message["id"], names)
                entry["files"] = [(a["filename"], a["content_type"],
                                   hashlib.sha256(files[a["url"].split("/attachments/")[1]]).hexdigest()[:16])
                                  for a in message["attachments"]]
                if step.op == "linked":
                    entry = _batch_named(entry, step.args["name"])
        if step.op == "approval" and "body" in entry:
            entry["body"] = _card(entry["body"])
        if out and entry == out[-1] and path.endswith("/typing"):
            continue
        out.append(entry)
    return out


def _card(body: dict[str, Any]) -> dict[str, Any]:
    """An approval card with the values discord.py writes at Discord's default left out (an embed's `flags`
    0, a button's `disabled` false) and each button's `custom_id` (minted per card on both sides) as `minted`."""
    embeds = [{k: v for k, v in e.items() if (k, v) != ("flags", 0)} for e in body.get("embeds", ())]
    rows = [row | {"components": [{k: "minted" if k == "custom_id" else v for k, v in b.items()
                                   if (k, v) != ("disabled", False)} for b in row["components"]]}
            for row in body.get("components", ())]
    return body | ({"embeds": embeds} if embeds else {}) | ({"components": rows} if rows else {})


_BATCH_NAME = re.compile(r"image_\d+\.(?:png|jpg|gif|webp)")


def _batch_named(entry: dict[str, Any], name: str) -> dict[str, Any]:
    def named(value: str) -> str:
        return name if _BATCH_NAME.fullmatch(value) else value

    body = entry.get("body", {})
    if "attachments" in body:
        body = {**body, "attachments": [{**a, "filename": named(a["filename"])} for a in body["attachments"]]}
    return {**entry, "body": body, "files": [(named(n), mime, data) for n, mime, data in entry.get("files", [])]}


class _Home:
    """The one thing the adapter reads from a profile home: its directory (for the threads it joined)."""

    def __init__(self, path: Path) -> None:
        self.path = path


def ours(standin: StandIn) -> DiscordAdapter:
    home = tempfile.TemporaryDirectory(prefix="discord-home-")
    standin.home = home   # ty: ignore[missing-attribute]  # removed with the stand-in
    settings = PlatformSettings(PLATFORM, token=Secret(TOKEN), extra={"api_url": standin.api}, secrets=GATES)
    return create(settings, _Home(Path(home.name)))  # ty: ignore[invalid-argument-type]


async def _first(adapter: Any, standin: StandIn, spec: dict[str, Any]) -> Inbound:
    seen: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(inbound: Inbound) -> None:
        if not seen.done():
            seen.set_result(inbound)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        await asyncio.to_thread(standin.say, spec)
        return await asyncio.wait_for(seen, 30)
    finally:   # the adapter stays open for what the case does next (`close` is the driver's)
        listening.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listening


async def seen(adapter: Any, standin: StandIn) -> Inbound:
    return await _first(adapter, standin, {"text": "thanks!"})


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    found = await _first(adapter, standin, step.args["spec"])
    return found, await adapter.fetch(found.media[0], 1 << 20)


async def step_ours(adapter: Any, standin: StandIn, step: Step, files: Path) -> dict[str, Any]:
    assert step.op == "approval"
    result = await adapter.send(approval(ReplyTarget(RIG_CHAT), step.args.get("command", COMMAND), REASON))
    return {"ok": result.outcome is Outcome.OK}


RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(DM), ChatType.DM)
RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=lambda: StandIn(TOKEN), url=lambda s: f"{s.url}#{s.ws_url}",
    main_setup=MAIN, ours=ours, chat=RIG_CHAT, received=received, prepare=prepare, ours_inbound=read_inbound,
    ours_seen=seen, ours_step=step_ours, main_extra=lambda step: {"command": COMMAND, "reason": REASON},
)
