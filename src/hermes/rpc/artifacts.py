"""Files, images and links delivered by a chat, projected from its existing transcript.

An artifact is a reference, never permission to read or launch the target. In particular, building
the index does no I/O. Replaying history after compaction or a rewind uses the same visible rows
as the conversation, without sending every tool result (or storing a second transcript) on desktop.
"""

import hashlib
import json
import ntpath
import posixpath
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Literal
from urllib.parse import unquote, urlsplit

from hermes.rpc.types import Message, MessageId, SessionId, TextPart, ToolResultPart


@dataclass(frozen=True, slots=True, kw_only=True)
class TerminalSource:
    token: str
    """Opaque identity of the attached terminal and its working directory."""


type ArtifactSource = Literal["host", "profile"] | TerminalSource


@dataclass(frozen=True, slots=True, kw_only=True)
class Artifact:
    kind: Literal["image", "file", "link"]
    value: str
    """Native path on the owning machine, web address or inline image."""
    identity: str
    """Comparison key within one machine. Differently spelled paths may refer to the same file."""
    label: str
    message: MessageId
    at: float
    """When the chat first delivered it, in Unix seconds."""
    source: ArtifactSource | None = None
    """Only host paths on a local connection can open directly on Desktop."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactPage:
    items: tuple[Artifact, ...]
    before: MessageId | None
    """Cursor for the next older page, even when this page had no deliveries. Null at the end."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WidgetOrigin:
    message: MessageId
    identity: str
    """The delivered HTML file whose widget proposed this user-confirmed prompt."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ReadArtifact:
    session: SessionId
    message: MessageId
    identity: str
    """Exactly one artifact of this message, resolved by the machine that wrote it."""
    thumbnail: bool = False
    """For an image grid, a small still instead of transferring the full original."""
    source: ArtifactSource | None = None
    """The listed source. Reject a stale click if the terminal has changed."""
    profile: str | None = None
    """Profile that owns the referenced delivery on this machine."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactFile:
    mime: str
    data: str
    """File bytes encoded as base64."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DownloadArtifact:
    delivery: ReadArtifact
    """Recheck the original message, owner and source on every read."""
    offset: int = 0
    """Byte offset, initially zero."""
    version: str | None = None
    """Required on continuation. A replacement never contributes to a partial save."""


@dataclass(frozen=True, slots=True, kw_only=True)
class ArtifactChunk:
    data: str
    """Up to 1 MiB, base64 encoded."""
    size: int
    """Total length in bytes."""
    version: str


_IMAGES = {"png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "avif"}
_FILES = _IMAGES | {"pdf", "txt", "json", "md", "csv", "xls", "xlsx", "doc", "docx", "ppt", "pptx", "html",
                    "zip", "tar", "gz", "avi", "flac", "m4a", "mkv", "mp3", "ogg", "opus", "wav", "webm", "mp4", "mov"}
_PACKAGE = re.compile(r"/(?:\.cache/pip|library/caches/pip|appdata/local/pip/cache)/|\.whl(?:\.metadata)?$"
                      r"|/packages/.+\.(?:tar\.gz|tar\.bz2|zip|egg)(?:\.metadata)?$", re.I)
_PATH = re.compile(r"(?:/|\\\\|[A-Za-z]:[\\/]|(?:~|\.\.?)[\\/])")
_IMAGE_DATA = re.compile(r"data:image/(png|jpe?g|gif|webp|svg\+xml|bmp|avif)[;,]", re.I)


def _reference(text: str, message: Message, *, explicit: bool = False) -> Artifact | None:
    value = text.strip().strip("\"'`").rstrip("`*),.;")
    if value.startswith("#media:"):
        value = unquote(value[7:])
        explicit = True
    if not value or any(ord(c) < 32 for c in value):
        return None

    at = message.created_at / 1000 if message.created_at >= 10_000_000_000 else message.created_at
    if data := _IMAGE_DATA.match(value):
        digest = hashlib.sha256(value.encode()).hexdigest()
        ext = data[1].lower().removesuffix("+xml")
        return Artifact(kind="image", value=value, identity="data:" + digest,
                        label=f"image.{ext}", message=message.id, at=at)

    web = value.startswith(("https://", "http://"))
    if web or value.startswith("file://"):
        try:
            parsed = urlsplit(value)
        except ValueError:
            return None
        path = unquote(parsed.path)
        if web:
            if not parsed.hostname or parsed.username is not None or any(c.isspace() for c in value):
                return None
        else:
            if parsed.netloc and parsed.netloc.lower() != "localhost":
                path = "\\\\" + parsed.netloc + path.replace("/", "\\")
            elif re.match(r"/[A-Za-z]:/", path):
                path = path[1:]
            value = path
    else:
        path = value
    if not web and (not _PATH.match(path) or any(ord(c) < 32 for c in path)):
        return None
    if not explicit and _PACKAGE.search(path.replace("\\", "/")):
        return None

    label = ntpath.basename(path.rstrip("/\\")) or value
    extension = posixpath.splitext(label)[1][1:].lower()
    if not web and not explicit and extension not in _FILES:
        return None
    if web:
        identity = value
    elif ntpath.isabs(value) and not value.startswith("/"):
        identity = ntpath.normcase(ntpath.normpath(value))
    elif value.startswith("/"):
        identity = posixpath.normpath("/" + value.lstrip("/"))
    else:
        identity = value
    return Artifact(kind="image" if extension in _IMAGES else "link" if web else "file",
                    value=value, identity=identity, label=label, message=message.id, at=at)


# Legacy transcripts also contain deliveries in prose. A local path on its own (e.g. a grep hit)
# is only a working file. A creation cue applies to paths after it on that same line.
_CREATED = re.compile(r"\b(?:creat(?:e[ds]?|ing)|wr(?:ote|itten)|sav(?:e[ds]?|ing)|generat(?:e[ds]?|ing)|"
                      r"(?:export|render)(?:ed|s|ing)?|produc(?:e[ds]?|ing))\b", re.I)
_MEDIA = re.compile(r"""`[^`\n]*`|(?<![\w#])MEDIA:[ \t]*(?:"([^"]+)"|'([^']+)'|`([^`]+)`|([^\s"`<>]+))""")
_MEDIA_LINE = re.compile(r"""[ \t]*MEDIA:[ \t]*((?:/|~[\\/]|\.\.?[\\/]|[A-Za-z]:[\\/])"""
                         r"""[^\n"`<>]*\.[A-Za-z0-9]{1,8})[ \t]*""")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_FILE_LINK = re.compile(r"""`[^`\n]*`|(?<![!\\])\[[^\]\n]{1,1024}\]\(("""
                        r"""(?:/(?![\\/])|[.~][\\/]|[A-Za-z]:[\\/]|file:///)[^\s)<>]+)\)""")
_PREVIEW = re.compile(r"[ \t]*::preview\{([^{}\n]{1,2048})\}[ \t]*")
_ATTRIBUTE = re.compile(r"""[ \t]*([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"']+))""")
_REFERENCES = re.compile(r"""(?P<image>!?)\[[^\]\n]{0,1024}\]\((?P<href>[^)\s]+)\)"""
                         r"""|(?P<url>https?://[^\s<>"')`]+)"""
                         rf"""|(?<![^\s("'`])(?P<path>{_PATH.pattern}[^\s"'`<>]+)""")


def _media(text: str, message: Message) -> Iterator[Artifact]:
    # An unquoted standalone path may contain spaces and apostrophes.
    if (single := _MEDIA_LINE.fullmatch(text)) and "MEDIA:" not in single[1]:
        if item := _reference(single[1], message, explicit=True):
            yield item
        return
    for tag in _MEDIA.finditer(text):
        if not tag.lastindex:
            continue  # inline code example
        value = tag[4].rstrip(".,;:!?)*") if tag[4] else tag[tag.lastindex]
        if item := _reference(value, message, explicit=True):
            yield item


def _preview(body: str) -> str:
    """Resolve a relative ::preview file against this session's cwd at read time."""
    cursor = 0
    path = ""
    while attr := _ATTRIBUTE.match(body, cursor):
        if attr[1] == "file":
            path = (attr[2] or attr[3] or attr[4] or "").strip()
        cursor = attr.end()
    if not path or body[cursor:].strip() or (":" in path and not re.match(r"[A-Za-z]:[\\/]", path)):
        return ""
    return path if _PATH.match(path) else "./" + path


def _lines(text: str) -> Iterator[str]:
    fence = ""
    for line in text.splitlines():
        if marker := _FENCE.match(line):
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
            continue
        if fence or line.lstrip().startswith(">"):
            continue
        yield line


def widget_source(message: Message, identity: str) -> bool:
    """Only a standalone preview directive in this assistant reply can own a widget prompt."""
    if message.role != "assistant" or message.display_kind == "hidden":
        return False
    for part in message.parts:
        if isinstance(part, TextPart):
            for line in _lines(part.text):
                if not (match := _PREVIEW.fullmatch(line)):
                    continue
                item = _reference(_preview(match[1]), message, explicit=True)
                if item and item.identity == identity and item.label.lower().endswith((".html", ".htm", ".xhtml")):
                    return True
    return False


_PROMPT_TOKEN = re.compile(
    r"(`+|~{3,})|(?<![\w/])@(file|folder|image|url|tool|line|terminal|session|git):"
    r'''(`[^`\n]+`|"(?:\\.|[^"\\\n])+"|'[^'\n]+'|[^\s`"']+)'''
    r"|:([\w-]{1,64})\[([^\]\n]{1,1024})\](?:\{name=([^}\n]{1,1024})\})?")


@dataclass(frozen=True, slots=True)
class PromptReference:
    kind: str
    value: str
    path: str
    start: int | None = None
    end: int | None = None


_LINES = re.compile(r":([1-9]\d{0,8})(?:-([1-9]\d{0,8}))?(?=$|[\s,.;!?])")


def prompt_references(text: str, *, approved: set[str] | None = None) -> Iterator[PromptReference]:
    # Keep in step with the prompt renderer. Consume code and quoted directives
    # whole, so an example or another token's label can never confer access.
    at = 0
    while (approved is None or approved) and (match := _PROMPT_TOKEN.search(text, at)):
        at = match.end()
        ticks, kind, raw, canonical, label, name = match.groups()
        if ticks:
            end = text.find(ticks, at)
            if end < 0:
                return
            at = end + len(ticks)
            continue
        if canonical in ("file", "image") and approved is None:
            yield PromptReference(canonical, name or label, name or label)
            continue
        if kind not in ("file", "folder", "image"):
            continue
        if approved is not None:
            if kind == "image":
                continue
            if match.start() and not text[match.start() - 1].isspace():
                continue
        quoted = raw[0] in "`'\""
        if raw.startswith('"') and '\\"' in raw:
            try:
                value = json.loads(raw)
            except ValueError:
                continue
        elif quoted:
            value = raw[1:-1]
        else:
            value = raw if raw == "." or raw.endswith("..") else raw.rstrip(",.;!?")
        suffix = None
        if kind == "file":
            if quoted and text.startswith(":", at):
                suffix = _LINES.match(text, at)
                if not suffix:
                    continue
                at = suffix.end()
            elif not quoted:
                suffix = _LINES.fullmatch(value, max(0, value.rfind(":")))
        if approved is not None:
            token = text[match.start():at]
            if token not in approved:
                continue
            start = text.rfind("\n", 0, match.start()) + 1
            if text.startswith(("    ", "\t"), start) or text[start:start + 4].lstrip().startswith(">"):
                continue
            if quoted and at < len(text) and not text[at].isspace() and text[at] not in ",.;!?)]}":
                continue
            approved.remove(token)
        if suffix:
            first = int(suffix[1])
            last = int(suffix[2] or suffix[1])
            path = value if quoted else value[:suffix.start()]
            yield PromptReference(kind, value, path, first, last)
        else:
            yield PromptReference(kind, value, value)


def prompt_file(message: Message, target: str) -> str | None:
    """A sent reference stays with the user row, never with the assistant's output library."""
    if not target or message.role != "user" or message.display_kind == "hidden":
        return None
    for part in message.parts:
        if isinstance(part, TextPart):
            for ref in prompt_references(part.text):
                if ref.kind in ("file", "image") and ref.value == target:
                    return ref.path
    return None


def linked_file(message: Message, target: str) -> str | None:
    """A named Markdown file link may be opened on demand without appearing
    in the library as a file the assistant produced."""
    if not target or message.role != "assistant" or message.display_kind == "hidden":
        return None
    for part in message.parts:
        if not isinstance(part, TextPart):
            continue
        for line in _lines(part.text):
            if any(match[1] == target for match in _FILE_LINK.finditer(line)):
                path = target if target.startswith("file:///") else unquote(target)
                item = _reference(path, message, explicit=True)
                return item.value if item and item.kind != "link" else None
    return None


def _prose(text: str, message: Message, *, producer: bool = False) -> Iterator[Artifact]:
    for line in _lines(text):
        if match := _PREVIEW.fullmatch(line):
            if message.role == "assistant" and (item := _reference(_preview(match[1]), message, explicit=True)):
                yield item
            continue
        yield from _media(line, message)
        cue = _CREATED.search(line)
        for match in _REFERENCES.finditer(line):
            raw = match["url"] or match["href"] or match["path"]
            delivered = match["image"] or raw.startswith(("https://", "http://", "#media:"))
            if not (delivered or producer or (cue and match.start() >= cue.end())):
                continue
            if item := _reference(raw, message):
                yield item


_PRODUCER = re.compile(r"(?:^|_)(?:creat(?:e|ion)|download|export|generat(?:e|ion)|render|save|speech|tts|write)"
                       r"(?:_|$)")
_OUTPUT = re.compile(r"artifact_(?:file|image|path|url)|files?_(?:created|modified|written)|"
                     r"(?:generated|output|result)_(?:file|image|path|url)|media_tag|saved_to|screenshot_path")
_PRODUCT = re.compile(r"(?:artifact|attachment|download|media)(?:s|_(?:file|image|path|url))?|"
                      r"(?:audio|image|video)(?:_(?:file|path|url))?|file_path|local_path|path")


def _fields(data: object, *, producer: bool, shell: bool, message: Message,
            output: bool = False, stdout: bool = False) -> Iterator[Artifact]:
    if isinstance(data, dict):
        for key, child in data.items():
            key = key.lower()
            if shell and key == "path" and isinstance(child, str) and (item := _reference(child, message)):
                yield item
                continue
            produced = bool(_OUTPUT.fullmatch(key) or (producer and _PRODUCT.fullmatch(key)))
            yield from _fields(child, producer=producer, shell=shell, message=message,
                               output=output or produced,
                               stdout=stdout or (shell and key in {"stdout", "output", "path"}))
    elif isinstance(data, list):
        for element in data:
            yield from _fields(element, producer=producer, shell=shell, message=message, output=output, stdout=stdout)
    elif isinstance(data, str):
        if stdout:
            yield from _prose(data, message)
        elif output:
            yield from _media(data, message)
            if item := _reference(data, message):
                yield item


def _tool(part: ToolResultPart, message: Message) -> Iterator[Artifact]:
    if part.is_error:
        return
    name = part.name.lower()
    producer = name.startswith("bfl_flux3_") or bool(_PRODUCER.search(name))
    text = part.content.strip()
    if text.startswith("<untrusted_tool_result") and text.endswith("</untrusted_tool_result>"):
        text = text.partition(">")[2].removesuffix("</untrusted_tool_result>").strip()
        text = text.split("\n\n", 1)[-1].strip()
    if name == "browser_vision":
        for match in re.finditer(r"Screenshot path:\s*([^\r\n<>]+)", text, re.I):
            if item := _reference(match[1], message):
                yield item
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        if producer or name == "terminal":
            yield from _prose(text, message, producer=producer)
        return
    if isinstance(data, dict) and data.get("success") is False:
        return
    if isinstance(data, dict) and data.get("_multimodal") is True:
        data = data.get("meta")
    yield from _fields(data, producer=producer, shell=name == "terminal", message=message)


def _items(message: Message) -> Iterator[Artifact]:
    if message.display_kind == "hidden":
        return
    for part in message.parts:
        if message.role == "assistant" and isinstance(part, TextPart):
            yield from _prose(part.text, message)
        elif message.role == "tool" and isinstance(part, ToolResultPart):
            yield from _tool(part, message)


def collect(messages: Iterable[Message]) -> tuple[Artifact, ...]:
    first: dict[str, Artifact] = {}
    for message in messages:
        for item in _items(message):
            first.setdefault(item.identity, item)
    return tuple(first.values())
