"""The one serializer: a typed user message to the text a provider is sent and the text a store keeps.

Everything model-facing is written here and nowhere else in the package: the notice envelope
(`notices.render`), the escaping of outside words that spell the tag, `main`'s image hint lines and
`[screenshot]` markers, the desktop's `@image:` references, where recall and plugin context ride.
Nothing reads what this writes back (a stored row is decoded from its parts, `rows`; only a row
written before parts were stored goes through `legacy`). A message is immutable and serializes to
the same bytes every time, so a request that repeats a message repeats its bytes (the prompt cache).
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import assert_never

from hermes.agent.compaction.policy import texts
from hermes.agent.conversation.parts import (
    Bare,
    Detail,
    Earlier,
    Image,
    ImageText,
    Kept,
    Layout,
    Part,
    PluginContext,
    Recalled,
    Relayed,
    Restated,
    Summary,
    Typed,
    Unattached,
    UserMessage,
)
from hermes.agent.notices import POLICY, DisplayKind, Kind, Notice, Placement, neutralise, render
from hermes.core.json import JsonObject
from hermes.tools import ImagePart, TextPart
from hermes.tools import Part as ToolPart

DEFAULT_CAPTION = "What do you see in this image?"


@dataclass(frozen=True, slots=True)
class Stored:
    """A user row as `main`'s columns hold it: what clients show, what the model is sent when that
    differs, and the row's label."""

    content: str
    api_content: str | None
    display_kind: DisplayKind | None


def _model_only(part: Part) -> bool:
    """Rides on the model's copy of the row, never on what is stored or shown."""
    match part:
        case Recalled() | PluginContext():
            return True
        case Notice():
            return part.spec.placement is Placement.MODEL_COPY
        case Typed() | Relayed() | Bare() | Image() | ImageText() | Unattached() | Earlier() | Summary() | Restated():
            return False
        case _:
            assert_never(part)


def _text(part: Part, *, escaped: bool) -> str | None:
    """A part's words in the row (None: it has none there)."""
    match part:
        case Typed(text) | Relayed(text):
            return neutralise(text) if escaped else text
        case Notice():
            return render(part)
        case Bare(_, text) | Recalled(text):
            return text      # Hermes' own words; a recall is a rendered notice whose body was neutralised
        case PluginContext(text) | ImageText(_, text):
            return neutralise(text) if escaped else text   # outside words: a file, a skill, a picture's description
        case Earlier(sent, shown):
            return sent if escaped else shown
        case Summary():
            return carrier(part)
        case Restated(text):
            return restated(text)
        case Image() | Unattached():
            return None
        case _:
            assert_never(part)


def _joined(parts: tuple[Part, ...], *, escaped: bool, pictures: bool) -> str:
    """The text parts joined by a blank line; beside pictures an empty caption is no text."""
    texts = [t for p in parts if (t := _text(p, escaped=escaped)) is not None]
    if pictures:
        texts = [t for t in texts if t]
    return "\n\n".join(texts)


def carrier(summary: Summary) -> str:
    """A compaction's summary as its row holds it (`main`'s three shapes, the frame strings in
    `compaction/texts.json`): on its own row, ahead of a kept row's text, or merged into it under the
    prior header; with a request restated after the end line. A carrier read from `main`'s row is its
    text exactly."""
    if summary.raw is not None:
        return summary.raw
    frame = texts()["frame"]
    end = frame["end"]
    match summary.layout:
        case Layout.OWN_ROW:
            text = f"{summary.text}\n\n{end}"
        case Layout.AHEAD:
            text = f"{summary.text}\n\n{end}\n\n{summary.prior}"
        case Layout.MERGED:
            inner = summary.text.removeprefix(f"{frame['open']}\n")   # one envelope around both
            text = f"{frame['prior_header']}\n{summary.prior}\n\n{frame['delimiter']}\n\n{inner}\n\n{end}"
        case _:
            assert_never(summary.layout)
    if not summary.restated:
        return text
    head, _, after = text.rpartition(end)
    return f"{head}{end}\n\n{restated(summary.restated)}{after}"


def restated(task: str) -> str:
    """A request said again after a summary (`main`'s in-progress frame)."""
    return f"{texts()['frame']['in_progress']}\n{task}"


def _hint(image: Image) -> str:
    if isinstance(image.source, Kept):
        return f"[Image attached at: {image.named}]"
    return f"[Image attached: {image.named}]"


def marker(image: Image) -> str:
    """`main`'s stored line for a picture where it stood in the row."""
    return f"[screenshot detail={image.detail}]" if image.detail is not Detail.UNNAMED else "[screenshot]"


def _caption(parts: tuple[Part, ...], images: tuple[Image, ...], *, escaped: bool) -> str | None:
    """The text part ahead of the pictures: the words (or `main`'s neutral question), then a hint line
    per hinted picture; None when there are no words and no hints."""
    words = _joined(parts, escaped=escaped, pictures=True).strip()
    hints = [_hint(i) for i in images if i.hinted]
    if hints:
        return f"{words or DEFAULT_CAPTION}\n\n" + "\n".join(hints)
    return words or None


def _picture(image: Image, url: str) -> JsonObject:
    inner: JsonObject = {"url": url}
    if image.detail is not Detail.UNNAMED:
        inner["detail"] = str(image.detail)
    return {"type": "image_url", "image_url": inner}


def sent(message: UserMessage, fetch: Callable[[Image], str | None] | None = None) -> str | list[JsonObject]:
    """What the model is sent for *message*: text, or a part list when it carries pictures. *fetch*
    (the replay of a stored row) gives a stored picture's URL again, None to send its marker line."""
    if len(message.parts) == 1 and isinstance(earlier := message.parts[0], Earlier):
        return _earlier(earlier, fetch)
    body = tuple(p for p in message.parts if not isinstance(p, Recalled | PluginContext))
    extra = "\n\n".join(text for p in message.parts if isinstance(p, Recalled | PluginContext)
                         and (text := _text(p, escaped=True)))
    images = message.images
    if images and all(i.data is None for i in images):     # read back from the store
        return _replayed(message, images, fetch)
    if not images:
        text = _joined(body, escaped=True, pictures=any(isinstance(p, ImageText) for p in body))
        return f"{text}\n\n{extra}" if extra else text
    out: list[JsonObject] = []
    if (caption := _caption(tuple(p for p in body if not isinstance(p, Image)), images, escaped=True)) is not None:
        out.append({"type": "text", "text": caption})
    for image in images:
        url = image.data if image.data is not None else fetch(image) if fetch is not None else None
        out.append(_picture(image, url) if url is not None else {"type": "text", "text": marker(image)})
    if extra:
        out.append({"type": "text", "text": extra})
    return out


def _earlier(row: Earlier, fetch: Callable[[Image], str | None] | None) -> str | list[JsonObject]:
    """A stored row's text as it was sent; with *fetch* (the replay), cut where its pictures stood and
    each picture still kept sent again (the text stays whole when none is)."""
    if fetch is None or not row.pieces:
        return row.sent
    out: list[JsonObject] = []
    again = 0
    for piece in row.pieces:
        if isinstance(piece, str):
            out.append({"type": "text", "text": piece})
        elif (url := fetch(piece) if isinstance(piece.source, Kept) else None) is not None:
            out.append(_picture(piece, url))
            again += 1
        else:
            out.append({"type": "text", "text": marker(piece)})
    return out if again else row.sent


def _replayed(message: UserMessage, images: tuple[Image, ...],
              fetch: Callable[[Image], str | None] | None) -> str | list[JsonObject]:
    """A stored row with pictures: its stored text, or (the replay, *fetch*) its caption with each
    picture still kept sent again. A desktop row (references, no hint lines) is never replayed."""
    row = stored(message).content
    if fetch is None or any(i.shown_as or not i.hinted for i in images):
        return row
    out: list[JsonObject] = []
    body = tuple(p for p in message.parts if not _model_only(p) and not isinstance(p, Image))
    if (caption := _caption(body, images, escaped=False)) is not None:
        out.append({"type": "text", "text": caption})
    again = 0
    for image in images:
        if (url := fetch(image) if isinstance(image.source, Kept) else None) is not None:
            out.append(_picture(image, url))
            again += 1
        else:
            out.append({"type": "text", "text": marker(image)})
    return out if again else row


def stored(message: UserMessage) -> Stored:
    """The row's columns: `content` what every client shows (the words as typed, without what rides
    on the model's copy only), `api_content` the model's text when it differs."""
    if len(message.parts) == 1 and isinstance(earlier := message.parts[0], Earlier):
        return Stored(earlier.shown, earlier.sent if earlier.sent != earlier.shown else None, display_kind(message))
    kept = tuple(p for p in message.parts if not _model_only(p))
    refs = [r for p in kept if isinstance(p, Image | ImageText | Unattached) and (r := p.shown_as)]
    images = tuple(p for p in kept if isinstance(p, Image))
    if refs:
        words = "\n\n".join(p.text for p in kept if isinstance(p, Typed))
        lines = ([words] if words else []) + refs + [marker(i) for i in images]
        content = "\n".join(lines)
    elif images:
        caption = _caption(tuple(p for p in kept if not isinstance(p, Image)), images, escaped=False)
        content = "\n".join(([caption] if caption is not None else []) + [marker(i) for i in images])
    else:
        notes = any(isinstance(p, ImageText) for p in kept)
        shown = tuple(p for p in kept if not (isinstance(p, ImageText) and not p.on_row))
        content = _joined(shown, escaped=False, pictures=notes) or _joined(kept, escaped=False, pictures=notes)
    model = sent(message) if not message.images else None   # a row with pictures is sent as parts
    api = model if isinstance(model, str) and model != content else None
    return Stored(content, api, display_kind(message))


def display_kind(message: UserMessage) -> DisplayKind | None:
    """How a client labels the row: a relayed note is `main`'s internal notification; a row that is
    Hermes' own (notices or a bare form, no words) is labelled by its kind; a person's row by nothing."""
    if any(isinstance(p, Relayed) for p in message.parts):
        return DisplayKind.INTERNAL
    if any(isinstance(p, Typed) and p.widget is not None for p in message.parts):
        return DisplayKind.HIDDEN
    if any(isinstance(p, Notice | Bare) and p.kind is Kind.STEER for p in message.parts):
        return POLICY[Kind.STEER].display_kind   # the person's words and files, sent mid-turn
    if any(isinstance(p, Typed | Image | ImageText) for p in message.parts):
        return None
    for part in message.parts:
        if isinstance(part, Notice | Bare):
            return POLICY[part.kind].display_kind
        if isinstance(part, Earlier) and part.kind is not None and not part.by_person:
            return POLICY[part.kind].display_kind
    return None


def tool_sent(content: str, parts: tuple[ToolPart, ...]) -> str | list[JsonObject]:
    """What the model is sent for a tool's result: its text, or, when the tool kept typed parts for a route
    that takes pictures, `main`'s part list (`{"type": "text", ...}`, `{"type": "image_url", ...}`). The one
    place a tool result's parts become a provider's content; the model layer maps that to each provider."""
    if not parts:
        return content
    sent: list[JsonObject] = []
    for part in parts:
        match part:
            case TextPart(text=text):
                sent.append({"type": "text", "text": text})
            case ImagePart(url=url, detail=detail):
                inner: JsonObject = {"url": url}
                if detail is not None:
                    inner["detail"] = detail
                sent.append({"type": "image_url", "image_url": inner})
            case _:
                assert_never(part)
    return sent
