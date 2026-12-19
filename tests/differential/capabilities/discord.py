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

A reply's pictures (`pictures`) go as one message per ten on both sides, its text the first caption, a linked
picture downloaded and named `image_<n>.<ext>` (its place among the message's files), a file by its name.

`voice`: `main`'s `/voice channel` (`join_voice_channel` bound to `#chat`), a spoken reply (`play_tts`) and
`/voice leave`, against the rewrite's `join_voice`, `speak` and `leave_voice`, with a voice server stand-in
(`tests/integration/discord_voice_standin.py`) and Alice already in the Lounge. Compared: the bot's voice
states, every frame it sent the voice server but heartbeats (they follow the clock; the DAVE version it
offers too: `main`'s davey is 0.1.7), the encryption mode, SPEAKING, that RTP audio arrived, and that nothing
was posted in the text channel. `main`'s side needs its `discord` extra's voice packages (`VOICE_SITE`:
`uv pip install --target <VOICE_SITE> --python <main's python> pynacl==1.6.2 davey==0.1.7`, `main`'s lock) and
a libopus for its PCM encoder (PyAV's, from this venv); the rewrite encodes with ffmpeg and needs neither.
"""

import asyncio
import base64
import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from tests.integration.discord_standin import ALICE, CHAT, DM, LOUNGE, StandIn
from tests.integration.discord_voice_standin import VoiceServer

from capabilities.harness import DELETE, EDIT, FILES, REACT, TYPING, Rig, Step, approval, file, linked, pictures
from hermes.core.secret import Secret
from hermes.gateway import ChatRef, ChatType, Inbound, PlatformSettings, ReplyTarget
from hermes.gateway.adapter import Joined as VoiceJoined
from hermes.gateway.platforms.discord import DiscordAdapter, create
from hermes.gateway.types import Outcome, ids

PLATFORM = "discord"
TOKEN = "main-token"
SITE = "/home/dev/workspaces/_refs/tmp/platforms/discord/site"
VOICE_SITE = "/home/dev/workspaces/_refs/tmp/gateway-platforms/discord-voice-site"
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
    "outbound:pictures": pictures(("photo.png", "a chart"), ("dance.gif", ""), "photo.jpg", ("photo.jpg", "a cat")),
    "outbound:pictures:twelve": pictures(*[("photo.png", f"chart {n}") for n in range(12)]),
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
    "voice": Step("voice", {"audio": SPEECH}),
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
if os.path.isdir(VOICE_SITE):   # PyNaCl and davey: main's discord extra installs them with discord.py[voice]
    sys.path.insert(1, VOICE_SITE)
import discord, discord.gateway, discord.http, discord.opus, yarl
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
    if case["step"]["op"] == "voice":   # main's /voice channel, then a spoken reply (play_tts), then /voice leave
        if not discord.opus.is_loaded():   # main's PCM playback needs a libopus; this host has PyAV's
            discord.opus.load_opus(case["libopus"])
        channel = adapter._client.get_channel(int(case["lounge"]))
        joined = await adapter.join_voice_channel(channel, text_channel_id=int(case["text"]))
        played = await adapter.play_tts(chat_id=case["text"],
                                        audio_path=os.path.join(case["files"], case["step"]["args"]["audio"]))
        await adapter.leave_voice_channel(channel.guild.id)
        return {"ok": bool(joined and played.success)}
    assert case["step"]["op"] == "approval"
    result = await adapter.send_exec_approval(case["chat"], case["command"], "agent:main:discord:dm:" + case["chat"],
                                              description=case["reason"])
    return {"ok": result.success}
'''.replace("GATES", repr(GATES)).replace("VOICE_SITE", repr(VOICE_SITE)).replace("SITE", repr(SITE)) \
    .replace("TOKEN", repr(TOKEN))


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    speech = files / SPEECH
    if step.op == "voice":   # Alice is in the Lounge; the voice server is trusted through SSL_CERT_FILE
        standin.voice = VoiceServer(files)
        standin.voice_states[ALICE["id"]] = LOUNGE
        previous = os.environ.get("SSL_CERT_FILE")
        os.environ["SSL_CERT_FILE"] = str(standin.voice.ca)
        standin.closers.append(lambda: _restore("SSL_CERT_FILE", previous))
    if step.op in ("file", "voice") and not speech.exists():
        ffmpeg = shutil.which("ffmpeg")
        assert ffmpeg is not None, "ffmpeg makes the voice file"
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                        "-c:a", "libopus", "-b:a", "48k", str(speech)], check=True, timeout=60)


def _restore(name: str, value: str | None) -> None:
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = value


def _libopus() -> str:
    """PyAV's own libopus (this host has no system one): `main`'s PCM playback loads it."""
    import av

    return str(next((Path(av.__file__).parent.parent / "av.libs").glob("libopus*")))


def _voice(standin: StandIn) -> dict[str, Any]:
    """What a voice case did: the bot's voice states, what it sent the voice server (heartbeats aside, which
    follow the clock), whether RTP audio arrived, and anything it posted in the text channel."""
    voice = standin.voice
    with voice.lock:
        frames = [f for f in voice.frames if f.get("op") != 3]
        packets = voice.packets
    identify = next((f["d"] for f in frames if f.get("op") == 0), {})
    return {"bot_voice": [v.get("channel_id") for v in standin.bot_voice],
            "voice_ops": [f.get("op") for f in frames],
            "identify": {k: v for k, v in identify.items() if k != "max_dave_protocol_version"},
            "mode": next(((f["d"].get("data") or {}).get("mode") for f in frames if f.get("op") == 1), None),
            "speaking": [f["d"] for f in frames if f.get("op") == 5], "audio": packets > 0,
            "posted": [m.get("content") for m in standin.sent(CHAT)]}


def _ids(text: str, names: dict[str, str]) -> str:
    return re.sub(r"\d{15,}", lambda m: names.setdefault(m.group(0), f"<m{len(names) + 1}>"), text)


def _ids_str(attachments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """An attachment's index as Discord reads it: `0` and `"0"` name the same part."""
    return [{**a, "id": str(a["id"])} if "id" in a else a for a in attachments]


def received(standin: StandIn, step: Step) -> list[dict[str, Any]] | dict[str, Any]:
    if step.op == "voice":
        return _voice(standin)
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
    if step.op == "voice":
        await (await adapter.socket.bot.client()).wait_until_ready()   # the server's channels and voice states
        chat = ChatRef(PLATFORM, ids.chat_id(CHAT), ChatType.GROUP)
        joined = await adapter.join_voice(chat, ids.user_id(ALICE["id"]))
        played = await adapter.speak(chat, files / step.args["audio"])
        left = await adapter.leave_voice(chat)
        return {"ok": joined == VoiceJoined("Lounge") and played and left}
    assert step.op == "approval"
    result = await adapter.send(approval(ReplyTarget(RIG_CHAT), step.args.get("command", COMMAND), REASON))
    return {"ok": result.outcome is Outcome.OK}


RIG_CHAT = ChatRef(PLATFORM, ids.chat_id(DM), ChatType.DM)
RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=lambda: StandIn(TOKEN), url=lambda s: f"{s.url}#{s.ws_url}",
    main_setup=MAIN, ours=ours, chat=RIG_CHAT, received=received, prepare=prepare, ours_inbound=read_inbound,
    ours_seen=seen, ours_step=step_ours,
    main_extra=lambda step: {"command": COMMAND, "reason": REASON} | (
        {"lounge": LOUNGE, "text": CHAT, "libopus": _libopus()} if step.op == "voice" else {}),
)
