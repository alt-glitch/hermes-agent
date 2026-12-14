"""Pixel work on an image before a model reads it: formats the vision APIs refuse re-encoded as PNG,
a region cropped at full resolution, a payload over the provider ceiling downscaled, and a request's pictures
brought within what a provider's `image_too_large` refusal said it takes (`fit`, the session's `Fitter`).

Pillow ships with Hermes. Import it on the first pixel operation and keep
the repair diagnostic for a damaged installation.
"""

import base64
import binascii
import hashlib
import io
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeGuard

from hermes.model.pictures import IMAGE_PARTS, PictureLimit

SUPPORTED = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
MAX_BASE64 = 20 * 1024 * 1024
RESIZE_TARGET = 5 * 1024 * 1024


class ImageError(ValueError):
    """The message is the model's to read."""


@dataclass(frozen=True, slots=True)
class Scale:
    orig: tuple[int, int]
    new: tuple[int, int]


@dataclass(frozen=True, slots=True)
class Crop:
    x: int
    y: int


def _pil() -> Any | None:
    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


def data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def normalize(data: bytes, mime: str) -> tuple[bytes, str]:
    if mime in SUPPORTED:
        return data, mime
    if mime == "image/svg+xml":
        raise ImageError("This is an SVG, which vision models cannot read directly, and no SVG rasterizer is installed "
                         "(tried cairosvg, svglib, rsvg-convert, inkscape). Convert the SVG to PNG first — e.g. open "
                         "it in a browser and screenshot it — then re-run vision_analyze on the PNG.")
    image = _pil()
    if image is not None:
        try:
            with image.open(io.BytesIO(data)) as img:
                converted = img if img.mode in ("RGB", "RGBA", "L") else img.convert("RGBA")
                out = io.BytesIO()
                converted.save(out, format="PNG")
            return out.getvalue(), "image/png"
        except Exception:
            pass
    if mime == "image/heic":
        raise ImageError("This is a HEIC/HEIF image (common for iPhone photos), which vision models cannot read "
                         "directly, and no HEIF decoder is available. Install one (`pip install pillow-heif`) and "
                         "re-run vision_analyze, or convert the image to PNG/JPEG first.")
    if mime == "image/avif":
        raise ImageError("This is an AVIF image, which vision models cannot read directly, and no AV1 decoder is "
                         "available. Upgrade Pillow (>= 11.3 bundles AVIF support) or install a pillow-heif build "
                         "with an AV1 codec, then re-run vision_analyze — or convert the image to PNG/JPEG first.")
    raise ImageError(f"Image format {mime!r} is not supported by the vision API and could not be converted to PNG "
                     "(install Pillow for raster conversion). Convert it to PNG or JPEG and try again.")


def crop(data: bytes, region: Any) -> tuple[bytes, Crop]:
    image = _pil()
    if image is None:
        raise ImageError("region cropping requires Pillow (run `hermes pm repair`); retry without the region "
                         "parameter.")
    if not (isinstance(region, list | tuple) and len(region) == 4
            and all(isinstance(v, int | float) and not isinstance(v, bool) for v in region)):
        raise ImageError("Invalid region: expected [x1, y1, x2, y2] as four numbers (pixel coordinates in the "
                         "original image).")
    try:
        with image.open(io.BytesIO(data)) as img:
            width, height = img.size
            x1, y1, x2, y2 = (int(v) for v in region)
            cx1, cy1, cx2, cy2 = (max(0, min(v, b)) for v, b in zip((x1, y1, x2, y2), (width, height) * 2,
                                                                    strict=True))
            if cx2 <= cx1 or cy2 <= cy1:
                raise ImageError(f"Invalid region [{x1}, {y1}, {x2}, {y2}]: crops to zero area after clamping to the "
                                 f"image bounds. The image is {width}x{height} px — pick x1<x2 and y1<y2 inside "
                                 f"[0, 0, {width}, {height}].")
            cut = img.crop((cx1, cy1, cx2, cy2))
            if cut.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                cut = cut.convert("RGB")
            out = io.BytesIO()
            cut.save(out, format="PNG")
    except ImageError:
        raise
    except Exception as error:
        raise ImageError(f"Failed to crop region: {error}") from error
    return out.getvalue(), Crop(cx1, cy1)


def longest_side(data: bytes) -> int | None:
    """The image's longer edge in pixels; None without Pillow or when it cannot be read."""
    image = _pil()
    if image is None:
        return None
    try:
        with image.open(io.BytesIO(data)) as img:
            return max(img.width, img.height)
    except Exception:
        return None


def decodes(data: bytes) -> bool:
    """Every frame of the image decodes (a valid header over a cut pixel stream does not); False
    without Pillow, since then nothing can tell."""
    image = _pil()
    if image is None:
        return False
    try:
        with image.open(io.BytesIO(data)) as img:
            for frame in range(getattr(img, "n_frames", 1)):
                img.seek(frame)
                img.load()
    except Exception:
        return False
    return True


def shrink(data: bytes, mime: str, budget: int = RESIZE_TARGET, *,
           max_side: int | None = None, jpeg: bool = False) -> tuple[str, Scale | None]:
    """A data URL within *budget* (and *max_side* pixels on its longer edge) when Pillow can make one:
    halve the dimensions (64 px floor) up to four times, JPEG walking quality 85/70/50 at each size
    (*jpeg*: a PNG too, which keeps a dense screenshot's text readable). Otherwise the best attempt
    (the caller checks the ceiling)."""
    raw = data_url(data, mime)
    side = longest_side(data) if max_side is not None else None
    if len(raw) <= budget and (side is None or max_side is None or side <= max_side):
        return raw, None
    image = _pil()
    if image is None:
        return raw, None
    try:
        img = image.open(io.BytesIO(data))
    except Exception:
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


def scale_note(scale: Scale | None, offset: Crop | None) -> str | None:
    parts = []
    if scale is not None:
        (ow, oh), (nw, nh) = scale.orig, scale.new
        fx, fy = (ow / nw if nw else 1.0), (oh / nh if nh else 1.0)
        axes = (f"any coordinates you report by {fx:.2f}" if f"{fx:.2f}" == f"{fy:.2f}"
                else f"any x coordinates you report by {fx:.2f} and any y coordinates by {fy:.2f}")
        parts.append(f"Image downscaled from {ow}x{oh} to {nw}x{nh} for vision; multiply {axes} to map back to the "
                     "original image.")
    if offset is not None:
        parts.append(f"Analysis was performed on a cropped region of the original image starting at offset "
                     f"({offset.x}, {offset.y}); coordinates are relative to that crop origin — add the offset to "
                     "map back to the full image.")
    return " ".join(parts) if parts else None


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
