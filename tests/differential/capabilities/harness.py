"""What one capability case is, how each side is driven, and the code that drives `main`'s adapter.

A `Rig` is one platform: its stand-in, how to build `main`'s adapter against it (Python run in `main`'s
interpreter, `main_setup`), how to build the rewrite's, and how to read what the stand-in received as
the fields that carry each capability (`received`). A `Step` is what a case does to both adapters, in
the terms the gateway uses on each side:

- `file`: one file the model asked to send (`MEDIA:` in a reply). `main` routes it as its gateway does
  (`BasePlatformAdapter._deliver_media_attachments`: images through `send_multiple_images` with a
  `file://` URL, audio through `send_voice` with `is_voice`, video through `send_video`, everything
  else through `send_document`); the rewrite gets one `Outbound` with an `OutFile` of that kind, as
  `delivery.feed` builds it.
- `edit` / `delete`: a message sent, then edited or deleted (the stream consumer's preview, the
  fresh-final cleanup).
- `typing`: one typing indicator.
- `react`: the reactions the gateway sets on the message a turn answers. `main`'s processing hooks
  (`on_processing_start`, then `on_processing_complete(SUCCESS)`) against the rewrite's `react` calls in
  the order `delivery.feed` makes them, with the emojis of the platform's `PlatformSpec.reactions`.
- `inbound`: one platform event with one file through `main`'s handler and the rewrite's reader; what
  the model is given: the media kind, its mime type, the text, and the file's bytes (digest).
- `linked`: a picture a reply links (`![alt](http://.../dance.gif)`, served from the case files by
  `serving`). `main`: `send_multiple_images` as its gateway calls it for the URLs `extract_images`
  found; the rewrite: `delivery.images.send` with the adapter's `send` as the write. What the
  platform received is the comparison (`main`'s result folds a picture and a text link into one
  flag); `ok` says the step ran. Private URLs are allowed on both sides
  (`HERMES_ALLOW_PRIVATE_URLS`): the server is on this host. Where a platform is handed the
  downloaded file's path (a local sidecar reads it), each side's path is in its own cache: `downloaded`
  reads both as `<downloaded>/<name>`, and `main`'s cache name (`img_<12 hex>.jpg`, whatever the
  picture) as the rewrite's name for it (the URL's file name; REASONS row "a picture a reply links").
- `pictures`: a reply's several pictures (linked ones and files) as one batch (`pictures`): `main`'s one
  `send_multiple_images` call against `delivery.images.send_all`, which groups them as the platform's
  messages carry them (`AdapterCaps.pictures`).

Each side gets its own instance of the same stand-in, so nothing one side does is seen by the other.
"""

import asyncio
import contextlib
import functools
import hashlib
import http.server
import re
import threading
from collections.abc import Awaitable, Callable, Generator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from hermes.core.i18n import Strings
from hermes.gateway import Adapter, ChatRef, Inbound, MediaKind, Outbound, Outcome, OutFile, ReplyTarget, texts
from hermes.gateway.delivery import images
from hermes.gateway.platforms import BY_NAME
from hermes.tools.net import UrlPolicy


class StandIn(Protocol):
    def close(self) -> None: ...


@dataclass(frozen=True)
class Step:
    """What a case does: `op` and its arguments, JSON for `main`'s side."""

    op: str
    args: Mapping[str, Any] = field(default_factory=dict)

    def json(self) -> dict[str, Any]:
        return {"op": self.op, "args": dict(self.args)}


def file(kind: str, name: str) -> Step:
    return Step("file", {"kind": kind, "name": name})


def linked(name: str, alt: str = "") -> Step:
    return Step("linked", {"name": name, "alt": alt})


def pictures(*items: tuple[str, str] | str) -> Step:
    """A reply's pictures as one batch, in order: a `(name, alt)` pair is a picture the reply links (served
    from the case files), a bare name an image file it names (`MEDIA:`). `main`: one `send_multiple_images`
    call (a streamed reply's batch, `run_notifications._deliver_media_from_response`); the rewrite:
    `delivery.images.send_all`."""
    return Step("pictures", {"items": [{"name": i[0], "alt": i[1], "linked": True} if isinstance(i, tuple)
                                       else {"name": i, "alt": "", "linked": False} for i in items]})


def approval(target: ReplyTarget, command: str, reason: str) -> Outbound:
    """The approval card the gateway sends (`delivery.feed._prompt`) for *command* with every choice offered
    and `main`'s default `approvals.timeout` (5 minutes)."""
    choices = texts.approval_choices("p-1", ("once", "session", "always", "deny"), Strings())
    return Outbound(target, texts.approval_buttons_card(command, reason, "5 minutes"),
                    buttons=texts.approval_rows(choices),
                    native=texts.approval_parts(command, reason, "5 minutes", choices))


EDIT = Step("edit", {"text": "Working on it", "edit": "Done: **all** good"})
DELETE = Step("delete", {"text": "a preview to remove"})
TYPING = Step("typing")
REACT = Step("react")


def inbound(mime: str, name: str, text: str = "") -> Step:
    return Step("inbound", {"mime": mime, "name": name, "text": text})


# Files the cases send, by name: real headers, so a side that sniffs the type sees the type.
FILES: Mapping[str, bytes] = {
    "photo.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02\x08\x02\x00\x00\x00\xfd\xd4\x9as"
                 b"\x00\x00\x00\x16IDATx\x9cc<!'\xc7\xc0\xc0\xc0\xc4\xc0\xc0\xc0\xc0\xc0\x00\x00\r\x04\x01\x08}q\xcaf"
                 b"\x00\x00\x00\x00IEND\xaeB`\x82",   # 2x2, decodable (an adapter that makes a thumbnail reads it)
    "photo.jpg": b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9",
    "voice.ogg": b"OggS\x00\x02" + b"\x00" * 20 + b"\x01\x13OpusHead\x01\x01\x38\x01\x80\xbb\x00\x00\x00\x00\x00",
    "song.mp3": b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 40,
    "clip.mp4": b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00\x00\x00\x08free",
    "report.pdf": b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n",
    "notes.txt": b"meeting at 5\n",
    "dance.gif": b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,"
                 b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;",   # 1x1, decodable
}
_URL = ".url"   # in the case files: where `serving` serves them


def write_files(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in FILES.items():
        (directory / name).write_bytes(data)
    return directory


@contextlib.contextmanager
def serving(directory: Path) -> Generator[str]:
    """The case files over HTTP on this host for as long as the block runs; the base URL is also kept
    in the directory, where both sides' `linked` steps read it."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, name="capability-files", daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    (directory / _URL).write_text(url)
    try:
        yield url
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


_MAIN_CACHE = re.compile(r".*/cache/images/img_[0-9a-f]{12}\.jpg")
_OUR_DOWNLOAD = re.compile(r".*/linked-cache/link_[0-9a-f]{12}/(?P<name>[^/]+)")


def downloaded(value: Any, step: Step) -> Any:
    """*value* (a recorded call) with each side's downloaded-picture path read as `<downloaded>/<name>`:
    `main`'s cache paths, in the order they appear, as the step's linked pictures in order."""
    names = iter([i["name"] for i in step.args["items"] if i["linked"]] if step.op == "pictures"
                 else [step.args["name"]] * 64)

    def read(value: Any) -> Any:
        if isinstance(value, str):
            if _MAIN_CACHE.fullmatch(value):
                return f"<downloaded>/{next(names)}"
            if (ours := _OUR_DOWNLOAD.fullmatch(value)) is not None:
                return f"<downloaded>/{ours['name']}"
            return value
        if isinstance(value, dict):
            return {k: read(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return type(value)(read(v) for v in value)
        return value

    return read(value)


async def send_linked(adapter: Adapter, target: ReplyTarget, step: Step, files: Path) -> dict[str, Any]:
    """The rewrite's side of a `linked` step: the picture through `delivery.images.send`."""
    image = images.Linked(served_url(files, step.args["name"]), step.args["alt"])
    fetcher = images.Fetcher(files / "linked-cache", {}, UrlPolicy(allow_private=True))
    sent = await images.send(image, target, adapter.caps, adapter.send, fetcher)
    return {"ok": sent is not images.Sent.NOTHING}


async def send_pictures(adapter: Adapter, target: ReplyTarget, step: Step, files: Path) -> dict[str, Any]:
    """The rewrite's side of a `pictures` step: the batch through `delivery.images.send_all`."""
    batch: list[images.Picture] = [
        images.Linked(served_url(files, i["name"]), i["alt"]) if i["linked"]
        else OutFile(str(files / i["name"]), MediaKind.IMAGE) for i in step.args["items"]]
    fetcher = images.Fetcher(files / "linked-cache", {}, UrlPolicy(allow_private=True))
    fates = await images.send_all(batch, target, adapter.caps, adapter.send, fetcher)
    return {"ok": any(fate is not images.Sent.NOTHING for fate in fates)}


def served_url(files: Path, name: str) -> str:
    return f"{(files / _URL).read_text()}/{name}"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


@dataclass(frozen=True)
class Rig:
    """One platform's way of driving both sides against its stand-in.

    `main_setup` is Python run in `main`'s interpreter before `MAIN_DRIVER`; it defines
    `async def make(case)` (the connected adapter for `case["url"]`), `async def close(adapter)`, and
    where the platform has them `async def react(adapter, case)` (the processing hooks on an event
    of the stand-in's shape) and `async def inbound(adapter, case)` (the event, through `main`'s
    handler; returns the `MessageEvent`). `ours` builds the rewrite's adapter for a stand-in;
    `ours_inbound` returns the rewrite's `Inbound` and the file's bytes as its `fetch` gives them.
    `ours_seen` makes the rewrite's adapter read the user's message a `react` case reacts to (the same
    event `main`'s `react` builds its event from). `prepare` puts what an inbound case needs into a
    stand-in (the file to download); `main_extra` adds to `main`'s case what its hooks need (the event).
    An op of the platform's own (`buttons`, a thread) is run by `ours_step` here and by
    `async def custom(adapter, case)` in `main_setup`."""

    platform: str
    cases: Mapping[str, Step]
    standin: Callable[[], Any]
    url: Callable[[Any], str]
    main_setup: str
    ours: Callable[[Any], Adapter]
    chat: ChatRef
    received: Callable[[Any, Step], Any]
    connect: bool = True
    prepare: Callable[[Any, Step, Path], None] | None = None
    ours_inbound: Callable[[Adapter, Any, Step], Awaitable[tuple[Inbound, bytes]]] | None = None
    ours_seen: Callable[[Adapter, Any], Awaitable[Inbound]] | None = None
    main_extra: Callable[[Step], Mapping[str, Any]] = lambda step: {}
    ours_step: Callable[[Adapter, Any, Step, Path], Awaitable[dict[str, Any]]] | None = None

    def main_case(self, capability: str, standin: Any, files: Path) -> dict[str, Any]:
        step = self.cases[capability]
        extra = {"image_url": served_url(files, step.args["name"])} if step.op.endswith("linked") else {}
        if step.op == "pictures":
            extra = {"images": [(served_url(files, i["name"]), i["alt"]) if i["linked"]
                                else ("file://" + quote(str(files / i["name"])), "") for i in step.args["items"]]}
        return {"id": f"{self.platform}:{capability}", "url": self.url(standin), "chat": self.chat.chat_id,
                "files": str(files), "step": step.json(), **extra, **self.main_extra(step)}


# --- the rewrite's side ----------------------------------------------------------------------------

def _ok(result: Any) -> bool:
    return result.outcome is Outcome.OK


async def drive_ours(rig: Rig, adapter: Adapter, standin: Any, step: Step, files: Path) -> dict[str, Any]:
    """Run `step` on the rewrite's adapter as the gateway would; the result in `main`'s terms."""
    if rig.connect:
        await adapter.connect()
    target = ReplyTarget(rig.chat)
    args = step.args
    try:
        match step.op:
            case "file":
                kind = MediaKind(args["kind"])
                path = str(files / args["name"])
                return {"ok": _ok(await adapter.send(Outbound(target, native=OutFile(path, kind))))}
            case "edit":
                sent = await adapter.send(Outbound(target, args["text"]))
                assert sent.message_id is not None, sent
                edited = await adapter.edit(sent.message_id, Outbound(target, args["edit"]))
                return {"ok": _ok(sent) and _ok(edited)}
            case "delete":
                sent = await adapter.send(Outbound(target, args["text"]))
                assert sent.message_id is not None, sent
                return {"ok": _ok(sent) and await adapter.delete(rig.chat, sent.message_id)}
            case "typing":
                await adapter.typing(rig.chat)
                return {"ok": True}
            case "react":
                working, done, _failed = BY_NAME[rig.platform].reactions or ("", "", "")
                assert rig.ours_seen is not None
                seen = await rig.ours_seen(adapter, standin)
                if working:
                    await adapter.react(seen.chat, seen.message_id, working)
                await adapter.react(seen.chat, seen.message_id, done)
                return {"ok": True}
            case "linked":
                return await send_linked(adapter, target, step, files)
            case "pictures":
                return await send_pictures(adapter, target, step, files)
            case "inbound":
                assert rig.ours_inbound is not None
                got, data = await rig.ours_inbound(adapter, standin, step)
                return {"inbound": [{"kind": m.kind.value, "mime": m.mime} for m in got.media], "text": got.text,
                        "digest": digest(data)}
        if rig.ours_step is not None:
            return await rig.ours_step(adapter, standin, step, files)
        raise AssertionError(f"no such step {step.op}")
    finally:
        await adapter.close()


def run_ours(rig: Rig, standin: Any, step: Step, files: Path) -> dict[str, Any]:
    return asyncio.run(drive_ours(rig, rig.ours(standin), standin, step, files))


# --- main's side -----------------------------------------------------------------------------------

MAIN_DRIVER = r'''
import asyncio, hashlib, json, os, sys
from urllib.parse import quote
from gateway.platforms.base import MessageType
os.environ["HERMES_ALLOW_PRIVATE_URLS"] = "true"

KINDS = {MessageType.PHOTO: "image", MessageType.VOICE: "voice", MessageType.AUDIO: "audio",
         MessageType.VIDEO: "video", MessageType.DOCUMENT: "document", MessageType.STICKER: "sticker"}


async def step(adapter, case):
    chat, args, op = case["chat"], case["step"]["args"], case["step"]["op"]
    if op == "file":
        path, kind = os.path.join(case["files"], args["name"]), args["kind"]
        if kind == "image":
            result = await adapter.send_multiple_images(chat_id=chat, images=[("file://" + quote(path), "")],
                                                        metadata={})
        elif kind in ("voice", "audio"):
            result = await adapter.send_voice(chat_id=chat, audio_path=path, metadata={}, is_voice=kind == "voice")
        elif kind == "video":
            result = await adapter.send_video(chat_id=chat, video_path=path, metadata={})
        else:
            result = await adapter.send_document(chat_id=chat, file_path=path, metadata={})
        return {"ok": result.success}
    if op == "linked":
        await adapter.send_multiple_images(chat_id=chat, images=[(case["image_url"], args["alt"])], metadata={})
        return {"ok": True}
    if op == "pictures":
        result = await adapter.send_multiple_images(chat_id=chat, images=[tuple(i) for i in case["images"]],
                                                    metadata={})
        return {"ok": result.success}
    if op == "edit":
        sent = await adapter.send(chat, args["text"])
        edited = await adapter.edit_message(chat, sent.message_id, args["edit"])
        return {"ok": sent.success and edited.success}
    if op == "delete":
        sent = await adapter.send(chat, args["text"])
        return {"ok": sent.success and await adapter.delete_message(chat, sent.message_id)}
    if op == "typing":
        await adapter.send_typing(chat, metadata=None)
        return {"ok": True}
    if op == "react":
        await react(adapter, case)
        return {"ok": True}
    if op == "inbound":
        event = await inbound(adapter, case)
        data = b""
        if event.media_urls:
            with open(event.media_urls[0], "rb") as handle:
                data = handle.read()
        media = [{"kind": KINDS.get(event.message_type, event.message_type.value), "mime": mime}
                 for mime in event.media_types]
        return {"inbound": media, "text": event.text, "digest": hashlib.sha256(data).hexdigest()[:16]}
    return await custom(adapter, case)


async def run(cases):
    out = {}
    for case in cases:
        try:
            adapter = await make(case)
        except Exception as error:   # reported as this case's result: the other cases still run
            out[case["id"]] = {"error": f"make: {error!r}"}
            continue
        try:
            out[case["id"]] = await step(adapter, case)
        except Exception as error:
            out[case["id"]] = {"error": repr(error)}
        finally:
            await close(adapter)
    return out


print(json.dumps(asyncio.run(run(json.load(sys.stdin)))))
'''
