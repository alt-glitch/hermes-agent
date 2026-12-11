"""A user message's parts as JSON, kept on its stored row (`messages.display_metadata`, key
`hermes_parts`) so the row is read back as the same parts, never re-derived from its text.

`{"v": 1, "parts": [...], "digest": ...}`: *digest* is the SHA-256 of the row's `content` and
`api_content` as written; a row whose text no longer matches it (`main` edited it) is not ours to
trust and is read from its text instead (`legacy`). A picture's bytes are never here: a kept file's
path or a URL, its media type and how it was shown. Decoding is strict: anything this build did not
write is `Undecodable`, and the row falls back to its text.
"""

import hashlib
from collections.abc import Mapping
from pathlib import Path
from typing import assert_never

from hermes.agent.conversation.parts import (
    AssistantMessage,
    Bare,
    Call,
    Detail,
    Earlier,
    Image,
    ImageText,
    Inline,
    Kept,
    Layout,
    Linked,
    Message,
    Part,
    PluginContext,
    Recalled,
    Relayed,
    Restated,
    Said,
    Stub,
    StubKind,
    Summary,
    Thought,
    ToolResult,
    Typed,
    Unattached,
    UserMessage,
)
from hermes.agent.conversation.wire import Stored
from hermes.agent.notices import Intent, Kind, Notice, notice_ref
from hermes.core.ids import InvalidId
from hermes.core.json import JsonObject, JsonValue

KEY = "hermes_parts"
VERSION = 1


class Undecodable(ValueError):
    """Parts this build cannot read back (another version's, or damaged)."""


def digest(content: str | None, api_content: str | None) -> str:
    raw = f"{content or ''}\x00{'' if api_content is None else api_content}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def encode(message: UserMessage, row: Stored) -> JsonObject | None:
    """The metadata for *message* stored as *row*. A part the model alone is sent is kept only when the
    row keeps the model's copy (`api_content`): a stored row holds what its columns hold. A row read
    from text (`Earlier`) keeps no parts: it is read from its text again."""
    if any(isinstance(p, Earlier) or (isinstance(p, Summary) and p.raw is not None) for p in message.parts):
        return None
    keep_model_only = row.api_content is not None
    parts: list[JsonValue] = [_part(p) for p in message.parts
                              if keep_model_only or not isinstance(p, Recalled | PluginContext)]
    return {KEY: {"v": VERSION, "parts": parts, "digest": digest(row.content, row.api_content)}}


def _part(part: Part) -> JsonObject:
    match part:
        case Typed(text):
            return {"t": "typed", "text": text}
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
        case PluginContext(text):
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


def stubbed(stub: Stub, content: str) -> JsonObject:
    """The metadata of a tool row compaction shortened (*content*: the row's stored text)."""
    out: JsonObject = {"t": "stub", "kind": stub.kind.value}
    if stub.archive is not None:
        out["archive"] = stub.archive
    if stub.skills:
        out["skills"] = list(stub.skills)
    if stub.failed:
        out["failed"] = True
    return {KEY: {"v": VERSION, "parts": [out], "digest": digest(content, None)}}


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


def decode_stub(metadata: Mapping[str, object], content: str) -> Stub | None:
    """The stub a tool row was shortened to (*content*: what the model is sent of it)."""
    part = _kept_part(metadata, content)
    if part is None:
        return None
    if part.get("t") != "stub":
        raise Undecodable("a tool row keeps a stub only")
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


def _decode_part(value: object) -> Part:
    if not isinstance(value, Mapping):
        raise Undecodable("a part is not an object")
    try:
        match value.get("t"):
            case "typed":
                return Typed(_str(value, "text"))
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
                return PluginContext(_str(value, "text"))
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


def message_json(message: Message) -> JsonObject:
    """*message* as the JSON a client is given (the wire's `message` beside a stored row): its role and
    its parts, each tagged by `t` as the store keeps them. A row read from text gives its text as one
    `earlier` part (what the model was sent and what clients show)."""
    match message:
        case UserMessage(parts):
            out: list[JsonValue] = []
            for part in parts:
                if isinstance(part, Earlier):
                    out.append({"t": "earlier", "sent": part.sent, "shown": part.shown,
                                **({"kind": str(part.kind)} if part.kind is not None else {})})
                elif isinstance(part, Summary) and part.raw is not None:
                    out.append({"t": "summary", "text": part.raw, "body": part.body})
                else:
                    out.append(_part(part))
            return {"role": "user", "parts": out}
        case AssistantMessage(parts, finish):
            said: list[JsonValue] = []
            for piece in parts:
                match piece:
                    case Said(text):
                        said.append({"t": "said", "text": text})
                    case Thought(text):
                        said.append({"t": "thought", "text": text})
                    case Call(call_id, name, arguments):
                        said.append({"t": "call", "id": call_id, "name": name, "arguments": arguments})
                    case Summary():
                        said.append({"t": "summary", "text": piece.raw, "body": piece.body} if piece.raw is not None
                                    else _summary(piece))
                    case _:
                        assert_never(piece)
            return {"role": "assistant", "parts": said, **({"finish": str(finish)} if finish is not None else {})}
        case ToolResult(call, name, body, state):
            content = body.content
            items: list[JsonValue] = [{"t": "text", "text": content}] if isinstance(content, str) else \
                [dict(p) for p in content]
            if isinstance(body, Stub):
                items = [{"t": "stub", "kind": body.kind.value, "content": items,
                          **({"archive": body.archive} if body.archive else {})}]
            return {"role": "tool", "call": call, "name": name, "state": state.value, "parts": items}
        case _:
            assert_never(message)
