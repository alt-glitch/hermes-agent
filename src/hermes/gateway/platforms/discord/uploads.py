"""Files to Discord: one message with one attachment (`files[0]` beside `payload_json`), or with
several pictures (`pictures`: `main`'s `send_multiple_images`, up to 10 per message).

A voice file goes out as a native voice message (flag 8192: a waveform, the duration, Ogg/Opus
only), transcoded with ffmpeg when it is not Ogg/Opus already, else as a plain audio file, as
`main` did. Every other kind is an attachment Discord previews by type. A file larger than the
channel's upload limit (20 MiB, more in a boosted guild) is refused before it is sent. A forum
channel takes no plain messages: the file starts a new post there.
"""

import asyncio
import base64
import contextlib
import logging
import mimetypes
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from hermes.core.i18n import Strings
from hermes.core.image_bytes import sniff
from hermes.gateway.platforms.discord.format import forum_title
from hermes.gateway.platforms.discord.rest import Rest, refusal
from hermes.gateway.platforms.http_client import Reply, write
from hermes.gateway.types import MediaKind, OutFile, SendResult

log = logging.getLogger("hermes.gateway.platforms.discord")

MiB = 1024 * 1024
DEFAULT_UPLOAD_LIMIT = 20 * MiB
PICTURES = 10   # attachments one message takes
VOICE_FLAG = 1 << 13
SILENT_FLAG = 1 << 12
_OPUS_RATE = 48000


async def upload(rest: Rest, channel_id: str, file: OutFile, base: dict[str, Any], *, limit: int,
                 forum: bool) -> SendResult:
    """Send *file* to *channel_id* as one message; *base* holds the message fields (mentions,
    nonce, flags, reply reference) the adapter set."""
    path = Path(file.path)
    try:
        data = await asyncio.to_thread(path.read_bytes)
    except OSError as error:
        return SendResult.refused(f"cannot read {file.path}: {error}")
    name = f"image_0.{extension(sniff(data) or 'image/png')}" if file.url else path.name   # `main`'s batch of one
    if len(data) > limit:
        return SendResult.refused(f"File too large for Discord upload: {name} is {len(data) / MiB:.1f} MB "
                                  f"(limit {limit / MiB:.0f} MB)")
    payload = dict(base)
    attachment: dict[str, Any] = {"id": "0", "filename": name}
    kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
    voice = await _voice(data, path) if file.kind is MediaKind.VOICE and not forum else None
    if voice is not None:
        data, seconds = voice
        name, kind = "voice-message.ogg", "audio/ogg"
        attachment = {"id": "0", "filename": name, "duration_secs": round(seconds, 2),
                      "waveform": base64.b64encode(bytes([128] * 256)).decode()}
        payload["flags"] = int(payload.get("flags") or 0) | VOICE_FLAG
    else:
        payload.pop("message_reference", None)   # `main` replied only with voice messages
        if file.caption:
            payload["content"] = file.caption[:2000]
    payload["attachments"] = [attachment]
    files = {"files[0]": (name, data, kind)}
    if forum:
        post = {"name": forum_title(file.caption or "") if file.caption else forum_title(name),
                "message": {k: v for k, v in payload.items() if k not in ("nonce", "enforce_nonce")}}
        answer = await write(rest.call("POST", f"/channels/{channel_id}/threads", body=post, files=files,
                                       timeout=120.0))
    else:
        answer = await write(rest.call("POST", f"/channels/{channel_id}/messages", body=payload, files=files,
                                       timeout=120.0))
    return _sent(answer, name)


async def pictures(rest: Rest, channel_id: str, items: tuple[OutFile, ...], base: dict[str, Any], *, limit: int,
                   forum: bool, strings: Strings) -> SendResult:
    """*items* as one message, its text the first caption (Discord has one body for them all). A
    picture the reply linked is named `image_<n>.<ext>` (its place among the message's files, its type
    from its bytes), a file by its own name, as `main` named them; a file over *limit* is left out with
    `main`'s notice in the text."""
    captions = [item.caption for item in items if item.caption]
    notices: list[str] = []
    files: dict[str, tuple[str, bytes, str]] = {}
    for item in items:
        path = Path(item.path)
        try:
            data = await asyncio.to_thread(path.read_bytes)
        except OSError as error:
            log.warning("discord: cannot read %s: %s", path.name, error)
            continue
        if len(data) > limit:
            notices.append(strings("platform.discord.media.image_skipped_too_large", filename=path.name,
                                   size_mb=f"{len(data) / MiB:.1f}", limit_mb=f"{limit / MiB:.0f}"))
            continue
        kind = sniff(data) or mimetypes.guess_type(path.name)[0] or "image/png"
        name = f"image_{len(files)}.{extension(kind)}" if item.url else path.name
        files[f"files[{len(files)}]"] = (name, data, kind)
    if not files:
        return SendResult.refused("none of the pictures could be attached")
    payload = {k: v for k, v in base.items() if k != "message_reference"}
    content = "\n".join(captions[:1] + notices)
    if content:
        payload["content"] = content[:2000]
    payload["attachments"] = [{"id": str(i), "filename": name} for i, (name, _, _) in enumerate(files.values())]
    if forum:
        post = {"name": forum_title(content) if content else forum_title(next(iter(files.values()))[0]),
                "message": {k: v for k, v in payload.items() if k not in ("nonce", "enforce_nonce")}}
        answer = await write(rest.call("POST", f"/channels/{channel_id}/threads", body=post, files=files,
                                       timeout=120.0))
    else:
        answer = await write(rest.call("POST", f"/channels/{channel_id}/messages", body=payload, files=files,
                                       timeout=120.0))
    return _sent(answer, ", ".join(name for name, _, _ in files.values()))


def extension(kind: str) -> str:
    """A downloaded picture's extension from its type (`main`'s `_image_ext_from_content_type`)."""
    if "jpeg" in kind or "jpg" in kind:
        return "jpg"
    if "gif" in kind:
        return "gif"
    if "webp" in kind:
        return "webp"
    return "png"


def _sent(answer: Reply | SendResult, name: str) -> SendResult:
    if isinstance(answer, SendResult):
        return answer
    if not answer.ok:
        return refusal(answer).result()
    message = answer.json() or {}
    if isinstance(message.get("message"), dict):   # a forum post answers with its thread
        message = message["message"]
    if not message.get("attachments"):
        return SendResult.refused(f"Discord accepted the message but attached no files ({name})")
    return SendResult.ok(str(message.get("id")))


async def _voice(data: bytes, path: Path) -> tuple[bytes, float] | None:
    """Ogg/Opus bytes and their length for a voice message: the file itself, or an ffmpeg transcode."""
    seconds = opus_seconds(data)
    if seconds is not None:
        return data, seconds
    converted = await asyncio.to_thread(_transcode, path)
    if converted is None:
        log.warning("discord: %s is not Ogg/Opus and could not be transcoded; sending it as audio", path.name)
        return None
    seconds = opus_seconds(converted)
    return (converted, seconds) if seconds is not None else None


def _transcode(path: Path) -> bytes | None:
    from hermes.core.platform import which

    ffmpeg = which("ffmpeg")
    if ffmpeg is None:
        return None
    handle, target = tempfile.mkstemp(suffix=".ogg")
    os.close(handle)
    try:
        done = subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", str(path), "-c:a", "libopus", "-b:a", "48k",
                               target], capture_output=True, timeout=30, check=False)
        return Path(target).read_bytes() if done.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(target)


def opus_seconds(data: bytes) -> float | None:
    """The playing time of an Ogg/Opus stream (last granule position less the pre-skip), or None
    when *data* is not Ogg/Opus. Discord shows it on the voice message's scrubber."""
    if data[:4] != b"OggS" or len(data) < 27:
        return None
    head = 27 + data[26]
    if data[head:head + 8] != b"OpusHead" or len(data) < head + 12:
        return None
    pre_skip = int.from_bytes(data[head + 10:head + 12], "little")
    granule, at = None, 0
    while data[at:at + 4] == b"OggS" and at + 27 <= len(data):
        body = at + 27 + data[at + 26]
        if body > len(data):
            break
        position = int.from_bytes(data[at + 6:at + 14], "little", signed=True)
        if position != -1:
            granule = position
        at = body + sum(data[at + 27:body])
    if granule is None:
        return None
    seconds = (granule - pre_skip) / _OPUS_RATE
    return seconds if seconds > 0 else None
