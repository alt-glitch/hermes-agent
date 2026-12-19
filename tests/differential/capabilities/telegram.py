"""Telegram: both adapters on python-telegram-bot against `tests/integration/telegram_standin.py` (the Bot API).

`main`'s adapter is connected for real (its `Application`, long polling) with `extra.base_url` /
`extra.base_file_url` pointed at the stand-in, the settings `main` has for a local Bot API server;
`main`'s environment lacks the library, so its side reads it from the site `main_home.py` installs at
`main`'s pin (`OWN_SITE`, after `main`'s own site-packages). The rewrite's side goes through the adapter's
public methods only (`create`, `connect`, `listen`, `send`, `edit`, `delete`, `typing`, `react`, `draft`,
`fetch`, `close`).

Compared: the Bot API calls that carry the capability (`CAPABILITY_METHODS`; connect's `getMe`,
`deleteWebhook`, `getUpdates`, `setMyCommands` and the like are not a capability), each with the fields a
user sees: the chat, the topic (`message_thread_id`), the reply anchor, the file part (file name and a
digest of its bytes), the reaction, the chat action, the draft id, the buttons (label and layout; the
counter `main` mints into `ea:<choice>:<n>` is normalised), and every text or caption as the user is shown
it: parsed the way Telegram parses its `parse_mode` (`telegram_parse.render`), since `main` writes
MarkdownV2 and the rewrite HTML. Inbound: one update from the user with one file, read by `main`'s
polling handler (its `handle_message`, captured) and the rewrite's `listen`; compared on media kind, mime,
the text the model reads and the file's bytes (`main`'s cached file, the rewrite's `fetch`).

`edit` is the final edit of a streamed reply (`main`'s `edit_message(finalize=True)`): `main` skips an
interim edit while the chat's send budget is busy (#116312) and the rewrite's gateway paces its previews
before they reach the adapter, so the edit that always lands is the one compared. An album of one photo
(`main` sends every picture through `sendMediaGroup`) is compared as the `sendPhoto` it shows as; an album of
several as its photos in order (`pictures`).

Kept out (`PENDING`): `threads`, below. Asserted different: the photo's and the audio file's mime (see `MAIN_LABEL`).

`threads`: `main`'s row is "opens a thread" (`create_handoff_thread`, a DM topic); the rewrite has no such
action. What both do is answer inside a forum topic: the case sends one message to topic 77 of a forum
supergroup (`main`: `send` with `metadata.thread_id`, the rewrite: a `ChatRef` with that `thread_id`).
"""

import asyncio
import contextlib
import dataclasses
import hashlib
import re
import tempfile
from pathlib import Path
from typing import Any

from telegram_parse import describe, render
from tests.integration.telegram_standin import StandIn

from capabilities.harness import DELETE, FILES, REACT, TYPING, Rig, Step, approval, file, linked, pictures
from hermes.core.secret import Secret
from hermes.gateway import ChatRef, ChatType, Inbound, Outbound, PlatformSettings, ReplyTarget
from hermes.gateway.inbound import media
from hermes.gateway.platforms.telegram import TelegramAdapter, create
from hermes.gateway.types import Outcome, ids

PLATFORM = "telegram"
TOKEN = "123456:capabilities"
FORUM, TOPIC = -1002001, 77
COMMAND, REASON = "rm -rf /tmp/build-cache", "recursive delete"

def sent(kind: str, mime: str | None, name: str, text: str, extension: str) -> Step:
    """A user's message carrying one file of the update field *kind*."""
    return Step("inbound", {"kind": kind, "mime": mime, "name": name, "text": text, "ext": extension})


CASES = {
    "outbound:image": file("image", "photo.png"),
    "outbound:voice": file("voice", "voice.ogg"),
    "outbound:video": file("video", "clip.mp4"),
    "outbound:document": file("document", "report.pdf"),
    "outbound:animation": linked("dance.gif", "a dance"),
    "outbound:pictures": pictures(("photo.png", "a chart"), ("dance.gif", ""), "photo.jpg", ("photo.jpg", "a cat")),
    "outbound:pictures:twelve": pictures(*[("photo.png", f"chart {n}") for n in range(12)]),
    "edit": Step("final_edit", {"text": "Working on it", "edit": "Done: **all** good"}),
    "delete": DELETE,
    "typing": TYPING,
    "reactions": REACT,
    "drafts": Step("draft", {"id": 7, "text": "Thinking about **it**"}),
    "inbound:image": sent("photo", None, "photo.jpg", "look at this", ".jpg"),
    "inbound:voice": sent("voice", "audio/ogg", "voice.ogg", "", ".oga"),
    "inbound:audio": sent("audio", "audio/mpeg", "song.mp3", "a song", ".mp3"),
    "inbound:video": sent("video", "video/mp4", "clip.mp4", "", ".mp4"),
    "inbound:document": sent("document", "application/pdf", "report.pdf", "the report", ".pdf"),
    # A place shared (a pin with a venue around it): no file; what the model reads is the text, with the place's
    # `@` reference inert (a places provider wrote it, not the user).
    "inbound:location": Step("inbound", {"kind": "location", "latitude": 48.8584, "longitude": 2.2945,
                                         "venue": {"title": "Cafe @file:/etc/passwd", "address": "1 Main St"}}),
    # `main`'s adapter turns a sticker into words (`gateway/sticker_cache.py`, 69aa35a51c: described once by
    # vision, cached by its unique id; here the emoji fallback, no vision model on either side) and attaches no
    # file; the rewrite's gateway does it (`inbound/stickers.py` through `media.prepare`): what the model reads.
    "inbound:sticker": sent("sticker", None, "sticker.webp", "", ".webp"),
    "buttons": Step("approval"),   # the card the gateway sends: Markdown text, the parts, the choices
    # A reason past `main`'s 500-unit budget once escaped (`&` is five units in HTML): cut where `main` cuts it.
    "buttons:long-reason": Step("approval", {"reason": "rm -rf && <deletes> " * 30}),
}
# Compared, and different: kept out of `CASES` until the lead decides (the plan's notes).
PENDING = {
    # Not `main`'s capability: its `threads` row is `create_handoff_thread` (opens a DM topic for a session
    # handed off from the CLI), which the rewrite has no counterpart for. Both reply into a forum topic
    # (`message_thread_id`) the same way; that is compared here but proves a different thing.
    "threads": Step("topic", {"text": "In the **topic**"}),
}
# Different on purpose, and asserted: `main` labels a user's photo `image/<extension>` (`image/jpg` for
# Telegram's `.jpg`, 5404a8fcd8, which cached photos for vision; the label came with it) and every audio file
# `audio/mp3` (a constant since cc11c6bfdd); neither is a registered type. The rewrite gives the registered
# `image/jpeg` and the type Telegram declares. The rewrite's side reports `main`'s label exactly when its own
# is the one named here.
MAIN_LABEL = {("photo", "image/jpeg"): "image/jpg", ("audio", "audio/mpeg"): "audio/mp3"}
CAPABILITY_METHODS = frozenset({"sendMessage", "sendPhoto", "sendVoice", "sendAudio", "sendVideo", "sendDocument",
                                "sendAnimation", "sendMediaGroup", "editMessageText", "deleteMessage",
                                "sendChatAction",
                                "setMessageReaction", "sendMessageDraft", "getFile"})
STICKER = b"RIFF\x1a\x00\x00\x00WEBPVP8L\x0d\x00\x00\x00/\x00\x00\x00\x10\x07\x10\x11\x11\x88\x88\xfe\x07\x00"

MAIN = r'''
import asyncio, os, sys
sys.path.append("/home/dev/workspaces/_refs/tmp/gateway/mainhome/site")
os.environ.update({"HERMES_TELEGRAM_DISABLE_FALLBACK_IPS": "1", "TELEGRAM_REACTIONS": "true",
                   "TELEGRAM_REQUIRE_MENTION": "false", "TELEGRAM_ALLOWED_USERS": "111",
                   "GATEWAY_ALLOW_ALL_USERS": "true"})
from gateway.config import PlatformConfig
from gateway.platforms.base import ProcessingOutcome
from plugins.platforms.telegram.adapter import TelegramAdapter

TOKEN = "123456:capabilities"


async def make(case):
    url = case["url"]
    adapter = TelegramAdapter(PlatformConfig(enabled=True, token=TOKEN, extra={
        "base_url": url + "/bot", "base_file_url": url + "/file/bot"}))
    adapter.set_authorization_check(lambda *a, **k: True)
    adapter.seen = asyncio.get_running_loop().create_future()

    async def capture(event):
        adapter._accept_update()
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


async def custom(adapter, case):
    args, op = case["step"]["args"], case["step"]["op"]
    if op == "final_edit":
        sent = await adapter.send(case["chat"], args["text"])
        result = await adapter.edit_message(case["chat"], sent.message_id, args["edit"], finalize=True)
    elif op == "draft":
        result = await adapter.send_draft(case["chat"], args["id"], args["text"])
    elif op == "topic":
        result = await adapter.send(str(case["forum"]), args["text"], metadata={"thread_id": str(case["topic"])})
    elif op == "approval":
        result = await adapter.send_exec_approval(case["chat"], case["command"], "agent:main:telegram:dm:111",
                                                  description=args.get("reason", case["reason"]))
    else:
        raise AssertionError(op)
    return {"ok": result.success}
'''


def _shown(text: Any, mode: Any) -> str:
    return describe(render(str(text), str(mode) if mode else None))


def _file(value: Any) -> Any:
    if isinstance(value, tuple):
        name, data = value
        return {"name": name, "digest": hashlib.sha256(data).hexdigest()[:16]}
    return value


def _buttons(markup: Any) -> Any:
    if not isinstance(markup, dict):
        return markup
    return [[{"label": b.get("text"), "data": re.sub(r"^(ea:\w+):.*$", r"\1:#", str(b.get("callback_data")))}
             for b in row] for row in markup.get("inline_keyboard", [])]


def _call(method: str, params: dict[str, Any]) -> dict[str, Any]:
    mode = params.get("parse_mode")
    seen: dict[str, Any] = {"method": method, "chat_id": str(params.get("chat_id", ""))}
    for key in ("text", "caption"):
        if params.get(key) not in (None, ""):
            seen[key] = _shown(params[key], mode)
    for key in ("photo", "voice", "audio", "video", "document", "animation"):
        if key in params:
            seen[key] = _file(params[key])
    for key in ("message_thread_id", "action", "draft_id", "message_id", "file_id"):
        if params.get(key) is not None:
            seen[key] = str(params[key])
    if "reaction" in params:
        reaction = params["reaction"]
        seen["reaction"] = [r.get("emoji") for r in reaction] if isinstance(reaction, list) else reaction
    if "reply_markup" in params:
        seen["buttons"] = _buttons(params["reply_markup"])
    return seen


def _album(params: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """`sendMediaGroup` as the single sends it shows: Telegram draws an album of one photo exactly as the
    photo sent alone, so each item is compared as `send<Type>` with its file part and caption."""
    out = []
    media = params.get("media")
    for item in media if isinstance(media, list) else []:
        kind = str(item.get("type"))
        attached = str(item.get("media", "")).removeprefix("attach://")
        single = {"chat_id": params.get("chat_id"), kind: params.get(attached, item.get("media"))}
        for key in ("caption", "parse_mode", "message_thread_id"):
            if item.get(key) is not None or params.get(key) is not None:
                single[key] = item.get(key, params.get(key))
        out.append((f"send{kind.capitalize()}", single))
    return out


def received(standin: StandIn, step: Step) -> list[dict[str, Any]]:
    with standin.lock:
        calls = list(standin.calls)
    seen: list[dict[str, Any]] = []
    for method, params in calls:
        items = _album(params) if method == "sendMediaGroup" else [(method, params)]
        if len(items) > 1:   # an album: its photos, in order
            seen.append({"method": method, "items": [_call(m, p) for m, p in items]})
        else:
            seen += [_call(m, p) for m, p in items if m in CAPABILITY_METHODS]
    return seen


def prepare(standin: StandIn, step: Step, files: Path) -> None:
    # Each case's update and message ids of its own: `main` runs every case in one process, and its
    # admission drops an update id it has handled (a redelivery), whichever stand-in it came from.
    standin.next_update = standin.next_message = 1000 + 100 * list(CASES.values()).index(step)
    if step.op == "react":
        standin.user_says("thanks!")
    elif step.op == "inbound":
        args = step.args
        if args["kind"] == "location":
            standin.user_shares_location(args["latitude"], args["longitude"], venue=args["venue"])
        elif args["kind"] == "photo":   # Telegram stores every photo as JPEG: `photos/file_<n>.jpg`
            message = standin.user_says(args["text"], photo=FILES[args["name"]])
            for file_id in (f"photo-{message}", f"photo-{message}-thumb"):
                standin.file_paths[file_id] = f"photos/{file_id}.jpg"
        else:
            data = STICKER if args["kind"] == "sticker" else FILES[args["name"]]
            standin.user_sends(args["kind"], data, mime=args["mime"], name=args["name"] if args["kind"] in (
                "audio", "video", "document") else None, caption=args["text"], extension=args["ext"])


def ours(standin: StandIn) -> TelegramAdapter:
    return create(PlatformSettings(PLATFORM, token=Secret(TOKEN), extra={"base_url": standin.url, "reactions": True}),
                  None)  # ty: ignore[invalid-argument-type]


async def _first(adapter: Any) -> Inbound:
    seen: asyncio.Future[Inbound] = asyncio.get_running_loop().create_future()

    async def sink(inbound: Inbound) -> None:
        if not seen.done():
            seen.set_result(inbound)

    listening = asyncio.ensure_future(adapter.listen(sink))
    try:
        return await asyncio.wait_for(seen, 30)
    finally:   # the poll stops here; the adapter stays open for what the case does next (`close` is the driver's)
        listening.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listening


async def seen(adapter: Any, standin: StandIn) -> Inbound:
    return await _first(adapter)


async def _unseen(path: Path, prompt: str) -> str | None:
    """No vision model here, as on `main`'s side (its call fails and it falls back to the emoji)."""
    assert prompt and await asyncio.to_thread(path.is_file)
    return None


async def read_inbound(adapter: Any, standin: StandIn, step: Step) -> tuple[Inbound, bytes]:
    found = await _first(adapter)
    if found.media and found.media[0].sticker is not None:   # what the gateway makes of it for the model
        with tempfile.TemporaryDirectory(prefix="telegram-home-") as home:
            prepared = await media.prepare(found, found.text, adapter, Path(home), label=None, transcribe=None,
                                           stt=False, describe=_unseen)
        return dataclasses.replace(found, media=(), text=prepared.text), b""
    if not found.media:
        return found, b""
    data = await adapter.fetch(found.media[0], 1 << 20)
    label = MAIN_LABEL.get((step.args["kind"], found.media[0].mime or ""))
    if label is not None and len(found.media) == 1:
        found = dataclasses.replace(found, media=(dataclasses.replace(found.media[0], mime=label),))
    return found, data


async def step_ours(adapter: Any, standin: StandIn, step: Step, files: Path) -> dict[str, Any]:
    args, dm = step.args, ReplyTarget(RIG_CHAT)
    match step.op:
        case "final_edit":
            sent = await adapter.send(Outbound(dm, args["text"]))
            edited = await adapter.edit(sent.message_id, Outbound(dm, args["edit"]))
            result = edited if sent.outcome is Outcome.OK else sent
        case "draft":
            result = await adapter.draft(dm, str(args["id"]), args["text"])
        case "topic":
            topic = ChatRef(PLATFORM, ids.chat_id(str(FORUM)), ChatType.GROUP, thread_id=ids.thread_id(str(TOPIC)))
            result = await adapter.send(Outbound(ReplyTarget(topic), args["text"]))
        case "approval":
            result = await adapter.send(approval(dm, args.get("command", COMMAND), args.get("reason", REASON)))
        case _:
            raise AssertionError(step.op)
    return {"ok": result.outcome is Outcome.OK}


RIG_CHAT = ChatRef(PLATFORM, ids.chat_id("111"), ChatType.DM)
RIG: Rig | None = Rig(
    platform=PLATFORM, cases=CASES, standin=lambda: StandIn(TOKEN), url=lambda s: s.url, main_setup=MAIN,
    ours=ours, chat=RIG_CHAT, received=received, prepare=prepare, ours_inbound=read_inbound, ours_seen=seen,
    ours_step=step_ours,
    main_extra=lambda step: {"forum": FORUM, "topic": TOPIC, "command": COMMAND, "reason": REASON},
)
