"""A message's parts as JSON, kept on its stored row (`messages.display_metadata`, key
`hermes_parts`) so the row is read back as the same parts, never re-derived from its text.

`{"v": 1, "parts": [...], "digest": ...}`: *digest* is the SHA-256 of the row's `content` and
`api_content` as written; a row whose text no longer matches it (`main` edited it) is not ours to
trust and is read from its text instead (`legacy`). A picture's bytes are never here: a kept file's
path or a URL, its media type and how it was shown. Decoding is strict: anything this build did not
write is `Undecodable`, and the row falls back to its text.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import assert_never

from hermes.agent.conversation import edits
from hermes.agent.conversation.parts import (
    Bare,
    Detail,
    Earlier,
    Ending,
    Image,
    ImageText,
    Inline,
    Kept,
    Layout,
    Linked,
    Part,
    PluginContext,
    Recalled,
    Relayed,
    Restated,
    Stub,
    StubKind,
    Summary,
    Typed,
    Unattached,
    Upload,
    UserMessage,
)
from hermes.agent.conversation.wire import Stored, stored
from hermes.agent.notices import Intent, Kind, Notice, notice_ref
from hermes.core.edits import FileEdit
from hermes.core.ids import InvalidId
from hermes.core.json import JsonObject, JsonValue
from hermes.core.program import Program, from_stored, stored_form
from hermes.tools import DeniedBy, Status

WITHHELD = "[Message withheld: a pre_llm_call policy hook blocked it.]"
KEY = "hermes_parts"
VERSION = 1


class Undecodable(ValueError):
    """Parts this build cannot read back (another version's, or damaged)."""


def digest(content: str | None, api_content: str | None) -> str:
    raw = f"{content or ''}\x00{'' if api_content is None else api_content}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def encode_message(message: UserMessage) -> tuple[Stored, JsonObject]:
    """Build the text columns and parts metadata from the same message."""
    row = stored(message)
    return row, encode(message, row) or {}


def encode(message: UserMessage, row: Stored) -> JsonObject | None:
    """The metadata for *message* stored as *row*. A part the model alone is sent is kept only when the
    row keeps the model's copy (`api_content`). A literal row keeps its interpretation across
    compaction even when the text would match a legacy control message."""
    if (message.parts and isinstance(message.parts[0], Earlier)
            and message == UserMessage.literal(row.content, row.api_content)):
        return {KEY: {"v": VERSION, "parts": [{"t": "literal"}], "digest": digest(row.content, row.api_content)}}
    if any(isinstance(p, Earlier) or (isinstance(p, Summary) and p.raw is not None) for p in message.parts):
        return None
    keep_model_only = row.api_content is not None
    parts: list[JsonValue] = [_part(p) for p in message.parts
                              if keep_model_only or not isinstance(p, Recalled | PluginContext)]
    return {KEY: {"v": VERSION, "parts": parts, "digest": digest(row.content, row.api_content)}}


def _part(part: Part) -> JsonObject:
    match part:
        case Typed(text, uploads, widget):
            typed: JsonObject = {"t": "typed", "text": text}
            if uploads:
                typed["uploads"] = [{"id": file.id, "name": file.name, "mime": file.mime} for file in uploads]
            if widget is not None:
                typed["widget"] = widget
            return typed
        case Relayed(text):
            return {"t": "relayed", "text": text}
        case Bare(kind, text):
            return {"t": "bare", "kind": str(kind), "text": text}
        case Notice():
            out: JsonObject = {"t": "notice", "kind": str(part.kind), "body": part.body, "intent": str(part.intent)}
            if part.ref is not None:
                out["ref"] = str(part.ref)
            return out
        case Recalled(text):
            return {"t": "recalled", "text": text}
        case PluginContext(text, revision):
            if revision:
                return {"t": "plugin", "text": text, "skill_revision": revision}
            return {"t": "plugin", "text": text}
        case Image():
            image: JsonObject = {"t": "image"}
            match part.source:
                case Kept(path, media_type):
                    image |= {"kept": str(path), "media_type": media_type}
                case Linked(url):
                    image["linked"] = url
                case Inline(media_type):
                    image["inline"] = media_type
            if part.detail is not Detail.UNNAMED:
                image["detail"] = str(part.detail)
            if part.shown_as is not None:
                image["shown_as"] = part.shown_as
            return image
        case ImageText():
            note: JsonObject = {"t": "image_text", "path": str(part.path), "text": part.text, "on_row": part.on_row}
            if part.shown_as is not None:
                note["shown_as"] = part.shown_as
            return note
        case Unattached(shown_as):
            return {"t": "unattached", "shown_as": shown_as}
        case Summary():
            return _summary(part)
        case Restated(text):
            return {"t": "restated", "text": text}
        case Earlier():
            raise AssertionError("a row read from text keeps no parts")
        case _:
            assert_never(part)


def _summary(summary: Summary) -> JsonObject:
    if summary.raw is not None:
        raise AssertionError("a carrier read from text keeps no parts")
    out: JsonObject = {"t": "summary", "text": summary.text, "body": summary.body, "layout": summary.layout.value}
    if summary.layout is not Layout.OWN_ROW:
        out["prior"] = summary.prior
    if summary.prior_kind is not None:
        out["prior_kind"] = str(summary.prior_kind)
    if summary.restated:
        out["restated"] = summary.restated
    if summary.archives:
        out["archives"] = list(summary.archives)
    if summary.skills:
        out["skills"] = list(summary.skills)
    return out


def carried(summary: Summary, content: str) -> JsonObject | None:
    """The metadata of an assistant carrier row (a summary merged into a reply or on its own row);
    None for one read from text."""
    if summary.raw is not None:
        return None
    return {KEY: {"v": VERSION, "parts": [_summary(summary)], "digest": digest(content, None)}}


def _stub(stub: Stub) -> JsonObject:
    out: JsonObject = {"t": "stub", "kind": stub.kind.value}
    if stub.archive is not None:
        out["archive"] = stub.archive
    if stub.skills:
        out["skills"] = list(stub.skills)
    if stub.failed:
        out["failed"] = True
    return out


def tool_parts(ended: Ending | None, stub: Stub | None, content: str,
               changes: tuple[FileEdit, ...] = (), program: Program | None = None) -> JsonObject | None:
    """The outcome belongs to the call, even when compaction shortens the result; so do the calls a code-mode
    program made (`program`, display only)."""
    if ended is None and stub is None and not changes and program is None:
        return None
    part: JsonObject = _stub(stub) if stub else {"t": "output"}
    if ended is not None:
        part["status"] = ended.status.value
        if ended.denied_by is not None:
            part["denied_by"] = ended.denied_by
        if ended.took is not None:
            part["duration_s"] = ended.took
        if ended.stopped:
            part["stopped"] = True
    if changes:
        part["edits"] = [{"path": change.path, "added": change.added, "removed": change.removed,
                          "host_path": change.host_path} for change in changes]
    if program is not None:
        part["program"] = stored_form(program)
    return {KEY: {"v": VERSION, "parts": [part], "digest": digest(content, None)}}


def _kept_part(metadata: Mapping[str, object], content: str | None) -> Mapping[str, object] | None:
    """The one part a reply's or a tool row's metadata keeps, None when none or its text changed."""
    kept = metadata.get(KEY)
    if kept is None:
        return None
    if not isinstance(kept, Mapping) or kept.get("v") != VERSION or not isinstance(parts := kept.get("parts"), list):
        raise Undecodable(f"{KEY} of an unknown version")
    if kept.get("digest") != digest(content, None):
        return None
    if len(parts) != 1 or not isinstance(parts[0], Mapping):
        raise Undecodable("a reply or tool row keeps exactly one part")
    return parts[0]


def decode_summary(metadata: Mapping[str, object], content: str | None) -> Summary | None:
    """The summary an assistant row carries (None: not a carrier this build wrote, or edited since)."""
    part = _kept_part(metadata, content)
    if part is None:
        return None
    decoded = _decode_part(part)
    if not isinstance(decoded, Summary):
        raise Undecodable("an assistant row keeps a summary only")
    return decoded


@dataclass(frozen=True, slots=True)
class ToolRow:
    """What a stored tool row's parts say: how the call ended and the stub a compaction left (each None when the
    row does not say)."""

    ended: Ending | None = None
    stub: Stub | None = None


def decode_tool(metadata: Mapping[str, object] | None, content: str) -> ToolRow:
    """Read an outcome only for the result whose text was stored with it."""
    if not metadata:
        return ToolRow()
    try:
        part = _kept_part(metadata, content)
        if part is None:
            return ToolRow()
        took = part.get("duration_s")
        ended = Ending(Status(_str(part, "status")), _denied_by(part.get("denied_by")),
                       float(took) if isinstance(took, int | float) and not isinstance(took, bool) and took >= 0
                       else None, part.get("stopped") is True) if "status" in part else None
        match part.get("t"):
            case "output":
                return ToolRow(ended, None)
            case "stub":
                return ToolRow(ended, _decode_stub(part, content))
    except ValueError:  # unreadable metadata or a status from a different version
        return ToolRow()
    return ToolRow()


_DENIED_BY: dict[object, DeniedBy] = {
    "person": "person", "expired": "expired", "withdrawn": "withdrawn", "policy": "policy",
    "hard_block": "hard_block", "hook": "hook"}


def _denied_by(value: object) -> DeniedBy | None:
    return _DENIED_BY.get(value) if isinstance(value, str) else None


def program_of(name: str, content: str, metadata: Mapping[str, object] | None) -> Program | None:
    """The calls a code-mode program made, kept with its `execute_code` row (None for any other row, an older one,
    or one whose text changed since)."""
    if name != "execute_code" or not metadata or KEY not in metadata:
        return None
    try:
        part = _kept_part(metadata, content)
    except Undecodable:
        return None
    return from_stored(part.get("program")) if part is not None else None


def file_edits(name: str, content: str, metadata: Mapping[str, object] | None,
               state: Status | None) -> tuple[FileEdit, ...]:
    if name not in {"write_file", "patch", "edit_file", "tool_call"} or state not in (None, Status.OK):
        return ()
    if metadata and KEY in metadata:
        try:
            part = _kept_part(metadata, content)
        except Undecodable:
            return ()
        if part is None:
            return ()
        if "edits" in part:
            return edits.restore(part["edits"])
    return edits.historical(name, content, metadata)


def _decode_stub(part: Mapping[str, object], content: str) -> Stub:
    skills = part.get("skills", [])
    failed = part.get("failed", False)
    if not isinstance(skills, list) or not all(isinstance(n, str) for n in skills) or not isinstance(failed, bool):
        raise Undecodable("a stub's skills or flag are not what this build writes")
    try:
        kind = StubKind(_str(part, "kind"))
    except ValueError as error:
        raise Undecodable(str(error)) from error
    return Stub(kind, content, _opt(part, "archive"), tuple(str(n) for n in skills), failed)


def decode(metadata: Mapping[str, object], content: str | None, api_content: str | None) -> UserMessage | None:
    """The parts kept on a row, None when the row has none or its text changed since. Raises
    `Undecodable` for parts this build did not write."""
    kept = metadata.get(KEY)
    if kept is None:
        return None
    if not isinstance(kept, Mapping) or kept.get("v") != VERSION or not isinstance(kept.get("parts"), list):
        raise Undecodable(f"{KEY} of an unknown version")
    if kept.get("digest") != digest(content, api_content):
        return None
    raw = kept["parts"]
    assert isinstance(raw, list)
    if raw == [{"t": "literal"}]:
        return UserMessage.literal(content or "", api_content)
    return UserMessage(tuple(_decode_part(p) for p in raw))


def _str(value: Mapping[str, object], key: str) -> str:
    field = value.get(key)
    if not isinstance(field, str):
        raise Undecodable(f"{key} is not text")
    return field


def _texts(value: Mapping[str, object], key: str) -> tuple[str, ...]:
    field = value.get(key, [])
    if not isinstance(field, list) or not all(isinstance(item, str) for item in field):
        raise Undecodable(f"{key} is not a list of text")
    return tuple(str(item) for item in field)


def _opt(value: Mapping[str, object], key: str) -> str | None:
    field = value.get(key)
    if field is not None and not isinstance(field, str):
        raise Undecodable(f"{key} is not text")
    return field


def _source(value: Mapping[str, object]) -> Kept | Linked | Inline:
    named = [key for key in ("kept", "linked", "inline") if key in value]
    if len(named) != 1:
        raise Undecodable("an image names no source or more than one")
    match named[0]:
        case "kept":
            return Kept(Path(_str(value, "kept")), _opt(value, "media_type"))
        case "linked":
            return Linked(_str(value, "linked"))
        case _:
            return Inline(_str(value, "inline"))


def _uploads(value: object) -> tuple[Upload, ...]:
    if not isinstance(value, list):
        raise Undecodable("uploads is not a list")
    files = []
    for item in value:
        if not isinstance(item, Mapping):
            raise Undecodable("invalid upload")
        ident = _str(item, "id")
        if len(ident) != 32 or any(char not in "0123456789abcdef" for char in ident):
            raise Undecodable("invalid upload id")
        files.append(Upload(ident, _str(item, "name"), _str(item, "mime")))
    return tuple(files)


def _decode_part(value: object) -> Part:
    if not isinstance(value, Mapping):
        raise Undecodable("a part is not an object")
    try:
        match value.get("t"):
            case "typed":
                return Typed(_str(value, "text"), _uploads(value.get("uploads", [])), _opt(value, "widget"))
            case "relayed":
                return Relayed(_str(value, "text"))
            case "bare":
                return Bare(Kind(_str(value, "kind")), _str(value, "text"))
            case "notice":
                ref = _opt(value, "ref")
                return Notice(Kind(_str(value, "kind")), _str(value, "body"), notice_ref(ref) if ref else None,
                              Intent(_str(value, "intent")))
            case "recalled":
                return Recalled(_str(value, "text"))
            case "plugin":
                return PluginContext(_str(value, "text"), _opt(value, "skill_revision"))
            case "image":
                return Image(_source(value), None, Detail(_opt(value, "detail") or ""), _opt(value, "shown_as"))
            case "image_text":
                on_row = value.get("on_row")
                if not isinstance(on_row, bool):
                    raise Undecodable("on_row is not a flag")
                return ImageText(Path(_str(value, "path")), _str(value, "text"), _opt(value, "shown_as"), on_row)
            case "unattached":
                return Unattached(_str(value, "shown_as"))
            case "summary":
                kind = _opt(value, "prior_kind")
                return Summary(_str(value, "text"), _str(value, "body"), Layout(_str(value, "layout")),
                               _opt(value, "prior") or "", Kind(kind) if kind else None, _opt(value, "restated") or "",
                               _texts(value, "archives"), _texts(value, "skills"))
            case "restated":
                return Restated(_str(value, "text"))
            case other:
                raise Undecodable(f"unknown part {other!r}")
    except (ValueError, InvalidId) as error:
        if isinstance(error, Undecodable):
            raise
        raise Undecodable(str(error)) from error
