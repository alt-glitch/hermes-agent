"""What the model receives for one inbound message, in `main`'s words (`gateway/run_inbound.py`
`_prepare_inbound_message_text`, `gateway/run.py` media notes, `gateway/inbound_reply_context.py`).

Each step wraps the result of the one before, so the reply pointer ends up outermost:

1. the text as written (a merged burst: its parts joined by newlines);
2. in a chat several people share one session in, the sender's name as `[name] `;
3. files, fetched through the adapter (at most `LIMIT` bytes) into the profile's media cache (`cache/images`,
   `cache/audio`, `cache/videos`, `cache/documents`, owner-only files named as `main` names them): an image or
   sticker becomes an attachment of the turn (the model sees the image itself), except a sticker the platform
   describes (Telegram's), which is read as `main`'s line saying what it shows (`stickers`), in place of the
   text; a voice note is handed to the transcriber and its words quoted, or the model is told where the audio
   is; an audio file, a video and any other document get a note saying where they are saved (a small text
   document's content is inlined where the adapter says its platform does, `AdapterCaps.inline_text_files`);
4. `[Replying to: "..."]` when the message answers another one.

A file the platform will not hand over is skipped with a warning; the turn still runs.
"""

import logging
import mimetypes
import os
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from hermes.core.media_delivery import Checked
from hermes.gateway.inbound import stickers
from hermes.gateway.types import Inbound, MediaKind, MediaRef

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.core.media_delivery import Policy
    from hermes.gateway.adapter import Adapter

log = logging.getLogger("hermes.gateway.media")

LIMIT = 20 * 1024 * 1024
INLINE_LIMIT = 100 * 1024
TEXT_EXTENSIONS = frozenset({
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".log", ".json", ".jsonl", ".ndjson", ".xml", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".conf", ".env", ".properties", ".html", ".htm", ".css", ".scss", ".sass", ".less",
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
})
_CACHE = {MediaKind.IMAGE: ("images", "img", ".jpg"), MediaKind.STICKER: ("images", "img", ".webp"),
          MediaKind.VOICE: ("audio", "audio", ".ogg"), MediaKind.AUDIO: ("audio", "audio", ".mp3"),
          MediaKind.VIDEO: ("videos", "video", ".mp4")}
_NAME_UNSAFE = re.compile(r"[\x00-\x1f\[\]|]")


@dataclass(frozen=True, slots=True)
class Heard:
    """A transcriber's answer: the words, or why there are none (`empty`: speech-to-text heard
    nothing; `error`: it failed)."""

    text: str = ""
    empty: bool = False
    error: str | None = None


type Transcriber = Callable[[Path], Awaitable[Heard]]
"""The speech-to-text hand-off for voice notes (the tools layer's transcription)."""


@dataclass(slots=True)
class Prepared:
    text: str
    images: list[Path] = field(default_factory=list)


def sender_label(name: str | None, user: str | None) -> str:
    """`main`'s label: one line, no control characters or `[`, `]`, `|`, at most 240 characters."""
    raw = " ".join((name or user or "user").split())
    return _NAME_UNSAFE.sub("", raw)[:240] or "user"


def shared(inbound: Inbound, group_per_user: bool, thread_per_user: bool) -> bool:
    """Whether several people talk to one session here (so each message names its sender)."""
    chat = inbound.chat
    if chat.is_dm:
        return False
    if chat.shared:
        return True
    return not thread_per_user if chat.thread_id else not group_per_user


def reply_pointer(quoted: str, *, own: bool) -> str:
    return f'[Replying to{" your previous message" if own else ""}: "{quoted}"]'


def duration(seconds: float | None) -> str:
    total = int(seconds or 0)
    return f"{total // 60}:{total % 60:02d}"


def document_note(name: str, path: Path, mime: str, *, inlined: bool) -> str:
    if mime.startswith("text/") and inlined:
        return (f"[The user sent a text document: '{name}'. Its content has been included below. "
                f"The file is also saved at: {path}]")
    if mime.startswith("text/"):
        return (f"[The user sent a text document: '{name}'. It is saved at: {path}. Its content is not inlined "
                "here. Read the cached file yourself before answering when the user's request involves its "
                "contents.]")
    return (f"[The user sent a document: '{name}'. It is saved at: {path}. Its text is not inlined here (it's a "
            "binary format such as PDF or DOCX). To read it, extract the document's text yourself — for example "
            "with the terminal tool or the ocr-and-documents skill — before answering, instead of asking the user "
            "to paste the contents.]")


def file_note(kind: MediaKind, name: str, path: Path) -> str:
    what, noun, verb, tool = (("an audio file attachment", "audio", "transcribe or process",
                               "a transcription or media tool") if kind is MediaKind.AUDIO else
                              ("a video attachment", "video", "inspect or process", "a video analysis or media tool"))
    return (f"[The user sent {what}: '{name}'. It is saved at: {path}. Its content is not inlined here. If the "
            f"user's request involves what the {noun} contains, {verb} it yourself — for example by passing the "
            f"path to {tool} — instead of asking the user to describe it. Only ask what to do with it if their "
            "intent is genuinely unclear.]")


def voice_text(heard: Heard | None, path: Path, ref: MediaRef) -> str:
    if heard is None:   # speech-to-text is off
        return f"[The user sent a voice message: {path} (duration: {duration(ref.duration)})]"
    if heard.error is not None:
        return f"[voice message could not be transcribed automatically; the audio is available at: {path}]"
    if heard.empty or not heard.text.strip():
        return ("[The user sent a voice message but it came through empty or inaudible — speech-to-text returned "
                "no words. Do not guess at the content; ask the user to resend or type it out.]")
    return f'"{heard.text.strip()}"\n[User sent audio: {path}]'


def cache(home: Path, ref: MediaRef, data: bytes) -> Path:
    """Write *data* where `main` caches this kind of file, owner-only."""
    if ref.kind is MediaKind.DOCUMENT:
        directory = home / "cache" / "documents"
        safe = (Path(ref.name).name if ref.name else "document").replace("\x00", "").replace("@", "_").strip()
        name = f"doc_{uuid.uuid4().hex[:12]}_{safe if safe not in ('', '.', '..') else 'document'}"
    else:
        folder, prefix, default = _CACHE[ref.kind]
        directory = home / "cache" / folder
        extension = (Path(ref.name).suffix if ref.name else "") or mimetypes.guess_extension(ref.mime or "") or default
        name = f"{prefix}_{uuid.uuid4().hex[:12]}{extension}"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / name
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    return target


async def prepare(inbound: Inbound, text: str, adapter: Adapter, home: Path, *, label: str | None,
                  transcribe: Transcriber | None, stt: bool, describe: stickers.Describer | None = None) -> Prepared:
    prepared = Prepared(f"[{label}] {text}" if label and text else text)
    notes: list[str] = []
    for ref in inbound.media:
        # A sticker the platform describes is read as `main`'s line, in place of the text (`stickers`).
        sticker = ref.sticker if ref.kind is MediaKind.STICKER else None
        if sticker is not None and (line := await stickers.known(home, sticker)) is not None:
            prepared.text = f"[{label}] {line}" if label else line
            continue
        try:
            data = await adapter.fetch(ref, LIMIT)
            path = cache(home, ref, data)
        except Exception as error:
            log.warning("%s: could not fetch %s %s: %s", inbound.chat.platform, ref.kind, ref.name or ref.ref, error)
            if sticker is not None:
                prepared.text = f"[{label}] {stickers.unseen(sticker)}" if label else stickers.unseen(sticker)
            continue
        if sticker is not None:
            line = await stickers.seen(home, sticker, path, describe)
            prepared.text = f"[{label}] {line}" if label else line
            continue
        if ref.kind in (MediaKind.IMAGE, MediaKind.STICKER):
            prepared.images.append(path)
        elif ref.kind is MediaKind.VOICE:
            heard = await _heard(transcribe, path) if stt else None
            spoken = voice_text(heard, path, ref)
            prepared.text = f"{spoken}\n\n{prepared.text}" if prepared.text else spoken
        elif ref.kind in (MediaKind.AUDIO, MediaKind.VIDEO):
            notes.append(file_note(ref.kind, ref.name or path.name, path))
        else:
            notes.append(_document(ref, path, data, adapter.caps.inline_text_files, prepared))
    for note in notes:
        prepared.text = f"{note}\n\n{prepared.text}"
    if inbound.reply_text:
        prepared.text = f"{reply_pointer(inbound.reply_text, own=inbound.reply_own)}\n\n{prepared.text}"
    return prepared


async def _heard(transcribe: Transcriber | None, path: Path) -> Heard:
    if transcribe is None:
        return Heard(error="no speech-to-text in this build")
    try:
        return await transcribe(path)
    except Exception as error:
        log.warning("transcribing %s failed: %s", path, error)
        return Heard(error=str(error))


def _document(ref: MediaRef, path: Path, data: bytes, inline: bool, prepared: Prepared) -> str:
    name = ref.name or path.name
    extension = Path(name).suffix.lower()
    mime = ref.mime or ""
    if mime in ("", "application/octet-stream"):
        mime = "text/plain" if extension in TEXT_EXTENSIONS else (mimetypes.guess_type(name)[0] or
                                                                   "application/octet-stream")
    inlined = False
    if inline and (extension in TEXT_EXTENSIONS or mime.startswith("text/")) and len(data) <= INLINE_LIMIT:
        try:
            content = data.decode("utf-8")
        except UnicodeDecodeError:
            content = None
        if content is not None:
            shown = re.sub(r"[^\w.\- ]", "_", ref.name or f"document{extension or '.txt'}")
            injected = f"[Content of {shown}]:\n{content}"
            prepared.text = f"{injected}\n\n{prepared.text}" if prepared.text else injected
            inlined = True
    return document_note(name, path, mime, inlined=inlined)


# --- out: files the model asks to send ----------------------------------------------------------

_AUDIO_EXTS = frozenset({".mp3", ".m4a", ".ogg", ".opus", ".wav", ".flac", ".aac", ".oga"})
_VOICE_EXTS = frozenset({".ogg", ".opus"})
_VIDEO_EXTS = frozenset({".mp4", ".mov", ".avi", ".mkv", ".webm", ".3gp"})
_IMAGE_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
_TAG = re.compile(r"""[`"'*_]{0,3}MEDIA:\s*(?P<path>`[^`\n]+`|"[^"\n]+"|'[^'\n]+'|(?:~/|/|[A-Za-z]:[/\\])[^\s`"']+)"""
                  r"""[`"'*_]{0,3}""")
_FENCED = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_INLINE = re.compile(r"`[^`\n]*`")
_QUOTED = re.compile(r"^>.*$", re.MULTILINE)
# A JSON string value (after `:`, `,`, `{` or `[`) that names a bare path after `MEDIA:`: stored tool-result
# text the model echoed, never a directive (`main` `_mask_json_string_media`, e8827ef704, #34375).
_JSON_VALUE = re.compile(r'(?<=[:,{\[])\s*"((?:[^"\\\n]|\\.)*)"')
_BARE_TAG = re.compile(r"MEDIA:\s*(?:~/|/|[A-Za-z]:[/\\])")
LONG_REPLY_CAPTION = "📎 Long reply: the full text is attached."


@dataclass(frozen=True, slots=True)
class Directive:
    path: Path
    kind: MediaKind
    checked: Checked | None = None   # its bytes when the delivery policy accepted it (None: taken when it is sent)


def directives(text: str, *, home: Home, policy: Policy) -> tuple[list[Directive], str]:
    """`MEDIA:<path>` lines in a reply (`main`'s directive), outside code and quotes, naming files
    that exist, and the text without them; `[[audio_as_voice]]` sends audio as a voice note and
    `[[as_document]]` sends every file as a document."""
    voice, as_document = "[[audio_as_voice]]" in text, "[[as_document]]" in text
    cleaned = text.replace("[[audio_as_voice]]", "").replace("[[as_document]]", "")
    protected = _protected(cleaned, home, policy)
    found: list[Directive] = []
    spans: list[tuple[int, int]] = []
    for match in _TAG.finditer(cleaned):
        at = match.start() + match.group(0).index("MEDIA:")   # the tag itself, not a quote or mark before it
        if any(start <= at < end for start, end in protected):
            continue
        raw = match.group("path").strip("`\"'")
        spans.append(match.span())
        path = policy.resolve(raw, home)
        if path is None or any(d.path == path for d in found):
            continue
        try:   # what the policy accepted is what may go out (harness item 65)
            checked: Checked | None = Checked.of(path)
        except OSError:
            checked = None   # its send says it could not be delivered, as before
        found.append(Directive(path, _kind(path, voice=voice, document=as_document), checked))
    for start, end in reversed(spans):
        cleaned = cleaned[:start] + cleaned[end:]
    if spans:
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if spans and not found:
        cleaned = (cleaned + "\nAn attachment was missing or could not be shared.").strip()
    return found, cleaned if (spans or voice or as_document) else text


def _protected(text: str, home: Home, policy: Policy) -> list[tuple[int, int]]:
    """Where a `MEDIA:` tag is an example or stored text, not a directive (`main`'s `_mask_protected_spans` and
    `_mask_json_string_media`, #35695, #34375): fenced code, quoted lines, JSON string values naming a bare path,
    and inline code, but for a whole tag in inline code whose file may be sent (models write paths as code) and the
    backticked path of a tag (`MEDIA: `/p``)."""
    spans = [m.span() for m in _FENCED.finditer(text)] + [m.span() for m in _QUOTED.finditer(text)]
    for code in _INLINE.finditer(text):
        if re.search(r"MEDIA:\s*$", text[max(0, code.start() - 20):code.start()]):
            continue
        inner = code.group(0)[1:-1].strip()
        if inner.upper().startswith("MEDIA:") and policy.resolve(inner[6:].strip().strip("`\"'"), home) is not None:
            continue
        spans.append(code.span())
    spans += [m.span(1) for m in _JSON_VALUE.finditer(text) if _BARE_TAG.search(m.group(1))]
    return spans


def _kind(path: Path, *, voice: bool, document: bool) -> MediaKind:
    extension = path.suffix.lower()
    if document:
        return MediaKind.DOCUMENT
    if extension in _IMAGE_EXTS:
        return MediaKind.IMAGE
    if extension in _VIDEO_EXTS:
        return MediaKind.VIDEO
    if extension in _AUDIO_EXTS:
        return MediaKind.VOICE if voice and extension in _VOICE_EXTS else MediaKind.AUDIO
    return MediaKind.DOCUMENT


def long_reply(home: Path, text: str) -> Path:
    """`main`'s attachment for a reply longer than the platform's message cap allows."""
    directory = home / "cache" / "documents"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / f"reply-{uuid.uuid4().hex[:8]}.md"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path
