"""A picture fitted to what a provider takes: downscaled (and re-encoded) until its data URL is within a byte
budget and its longer edge within a pixel cap.

`shrink` is the one resizer (the vision tool, pictures embedded in a conversation, and the retry after a provider
refused a picture as too large all use it). `PictureLimit` is what a provider's `image_too_large` refusal says, and
`fit` applies one to a request's messages.

Pillow ships with Hermes; it is imported on the first pixel operation, and without it nothing is resized.
"""

import base64
import binascii
import hashlib
import io
import math
import re
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import TypeGuard

IMAGE_PARTS = frozenset({"image_url", "input_image"})
SHRINK_TARGET = 4 * 1024 * 1024   # main: 4 MB leaves headroom under Anthropic's 5 MB
SIDE_CAP = 8000                   # main: Anthropic's per-side cap, when the refusal names none
_PATCHES = re.compile(r"exceeding the limit of\s*(\d{2,7})")
_UNREADABLE = (OSError, ValueError, SyntaxError)   # what Pillow raises for bytes it cannot read as an image
_SIDE = re.compile(r"max allowed size(?:\s+for [^:]+)?:\s*(\d{3,5})\s*pixels?")


@dataclass(frozen=True, slots=True)
class Scale:
    orig: tuple[int, int]
    new: tuple[int, int]


def pillow() -> ModuleType | None:
    """Pillow's `Image` module, or None when it is not installed."""
    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


def data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def longest_side(data: bytes) -> int | None:
    """The image's longer edge in pixels; None without Pillow or when it cannot be read."""
    image = pillow()
    if image is None:
        return None
    try:
        with image.open(io.BytesIO(data)) as img:
            return max(img.width, img.height)
    except (*_UNREADABLE, image.DecompressionBombError):
        return None


def shrink(data: bytes, mime: str, budget: int, *,
           max_side: int | None = None, jpeg: bool = False) -> tuple[str, Scale | None]:
    """A data URL within *budget* (and *max_side* pixels on its longer edge) when Pillow can make one:
    halve the dimensions (64 px floor) up to four times, JPEG walking quality 85/70/50 at each size
    (*jpeg*: a PNG too, which keeps a dense screenshot's text readable). Otherwise the best attempt
    (the caller checks the ceiling)."""
    raw = data_url(data, mime)
    side = longest_side(data) if max_side is not None else None
    if len(raw) <= budget and (side is None or max_side is None or side <= max_side):
        return raw, None
    image = pillow()
    if image is None:
        return raw, None
    try:
        img = image.open(io.BytesIO(data))
    except (*_UNREADABLE, image.DecompressionBombError):
        return raw, None
    png = mime == "image/png" and not jpeg
    fmt, out_mime = ("PNG", "image/png") if png else ("JPEG", "image/jpeg")
    if not png and img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    orig = previous = (img.width, img.height)
    best = raw
    for attempt in range(5):
        if attempt:
            w, h = max(int(img.width * 0.5), 64), max(int(img.height * 0.5), 64)
            if w == 64 and img.width:
                h = max(int(img.height * (64 / img.width)), 64)
            elif h == 64 and img.height:
                w = max(int(img.width * (64 / img.height)), 64)
            if (w, h) == previous:
                break
            img, previous = img.resize((w, h), image.LANCZOS), (w, h)
        fits = max_side is None or max(img.width, img.height) <= max_side
        for quality in ((None,) if png else (85, 70, 50)):
            buffer = io.BytesIO()
            img.save(buffer, format=fmt, **({} if quality is None else {"quality": quality}))
            best = data_url(buffer.getvalue(), out_mime)
            if len(best) <= budget and fits:
                return best, Scale(orig, (img.width, img.height)) if (img.width, img.height) != orig else None
    return best, Scale(orig, (img.width, img.height)) if (img.width, img.height) != orig else None


@dataclass(frozen=True, slots=True)
class PictureLimit:
    """The largest picture a provider takes, as its `image_too_large` refusal states it: the data URL's length in
    bytes, and the longer edge in pixels."""

    max_bytes: int = SHRINK_TARGET
    max_side: int = SIDE_CAP

    @classmethod
    def of(cls, refusal: str) -> PictureLimit:
        """main's `_image_error_max_dimension`: OpenAI's Codex Responses names a budget of 32 px patches (a square
        is the worst case, so a side of isqrt(budget) * 32 px); Anthropic names a per-side cap in pixels. A side
        outside 512..8000 px is not believed."""
        text = refusal.lower()
        side = None
        if "patches after processing" in text:
            if match := _PATCHES.search(text):
                side = math.isqrt(int(match.group(1))) * 32
        elif "image" in text and "dimension" in text and (match := _SIDE.search(text)):
            side = int(match.group(1))
        return cls(max_side=side if side is not None and 512 <= side <= SIDE_CAP else SIDE_CAP)

    def tighter(self, other: PictureLimit) -> PictureLimit:
        return PictureLimit(min(self.max_bytes, other.max_bytes), min(self.max_side, other.max_side))


Shrunk = MutableMapping[tuple[bytes, PictureLimit], str | None]
"""Pictures already fitted: (sha256 of the data URL, limit) -> the fitted URL (None: it cannot fit)."""


def fit(messages: Sequence[Mapping[str, object]], limit: PictureLimit, shrunk: Shrunk | None = None
        ) -> tuple[tuple[Mapping[str, object], ...], bool]:
    """*messages* with every data-URL picture over *limit* shrunk to it (a part that cannot be brought within it
    stays as it was), and whether every picture over it now fits. Links (`https:`) are the provider's to fetch and
    stay. The same picture under the same limit always shrinks to the same bytes; *shrunk* keeps them, so a
    conversation that sends a picture in every request shrinks it once."""
    out: list[Mapping[str, object]] = []
    whole = True
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list | tuple) or not any(_is_picture(part) for part in content):
            out.append(message)
            continue
        parts = []
        for part in content:
            if _is_picture(part):
                part, fits = _fitted(part, limit, shrunk)
                whole = whole and fits
            parts.append(part)
        out.append({**message, "content": parts})
    return tuple(out), whole


def _is_picture(part: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(part, Mapping) and part.get("type") in IMAGE_PARTS


def _fitted(part: Mapping[str, object], limit: PictureLimit, memo: Shrunk | None
            ) -> tuple[Mapping[str, object], bool]:
    value = part.get("image_url")
    url = value.get("url") if isinstance(value, Mapping) else value
    if not isinstance(url, str):
        return part, True
    if memo is None:
        shrunk = fitted_url(url, limit)
    else:
        key = (hashlib.sha256(url.encode()).digest(), limit)
        shrunk = memo[key] if key in memo else memo.setdefault(key, fitted_url(url, limit))
    if shrunk is None:
        return part, False
    if shrunk == url:
        return part, True
    return {**part, "image_url": {**value, "url": shrunk} if isinstance(value, Mapping) else shrunk}, True


def fitted_url(url: str, limit: PictureLimit) -> str | None:
    """*url* within *limit* (itself when it already fits or is not a `data:` URL); None when it is over the limit
    and no smaller form fits. The axis that was over decides: a pixel downscale may re-encode to more bytes (PNG),
    and that is fine when only the side was over."""
    if not url.startswith("data:"):
        return url
    header, _, payload = url.partition(",")
    try:
        raw = base64.b64decode(payload, validate=False)
    except (binascii.Error, ValueError):
        return None if len(url) > limit.max_bytes else url
    side = longest_side(raw)
    if len(url) <= limit.max_bytes and (side is None or side <= limit.max_side):
        return url
    mime = header.removeprefix("data:").split(";", 1)[0].strip()
    shrunk, _scale = shrink(raw, mime if mime.startswith("image/") else "image/jpeg", limit.max_bytes,
                            max_side=limit.max_side)
    new_side = longest_side(base64.b64decode(shrunk.partition(",")[2]))
    if len(shrunk) > limit.max_bytes or (new_side is not None and new_side > limit.max_side):
        return None
    return shrunk
