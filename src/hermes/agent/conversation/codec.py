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
    Bare,
    Detail,
    Earlier,
    Image,
    ImageText,
    Inline,
    Kept,
    Linked,
    Part,
    PluginContext,
    Recalled,
    Relayed,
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
    if any(isinstance(p, Earlier) for p in message.parts):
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
        case Earlier():
            raise AssertionError("a row read from text keeps no parts")
        case _:
            assert_never(part)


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
            case other:
                raise Undecodable(f"unknown part {other!r}")
    except (ValueError, InvalidId) as error:
        if isinstance(error, Undecodable):
            raise
        raise Undecodable(str(error)) from error
