"""Pixel work on an image before a model reads it: formats the vision APIs refuse re-encoded as PNG,
a region cropped at full resolution, and a payload over the provider ceiling downscaled.

Pillow is the optional `vision` package: present only when the provisioner says so, imported when
first used. Without it a supported image still goes through as it is; what needs pixels fails
with `main`'s message naming the fix.
"""

import base64
import io
import struct
import zlib
from dataclasses import dataclass
from typing import Any

from hermes.tools.registry.types import Provisioner

SUPPORTED = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
MAX_BASE64 = 20 * 1024 * 1024
RESIZE_TARGET = 5 * 1024 * 1024
EXTRA = "vision"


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


def _pil(packages: Provisioner) -> Any | None:
    if not packages.available(EXTRA):
        return None
    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


# What Pillow raises on bytes it cannot read: not an image, a cut or corrupt stream (its decoders raise
# OS, value, syntax, end-of-file, struct and zlib errors), or a decompression bomb.
_UNREADABLE: tuple[type[Exception], ...] = (OSError, ValueError, SyntaxError, EOFError, struct.error, zlib.error)


def unreadable(packages: Provisioner) -> tuple[type[Exception], ...]:
    """The exceptions that mean the bytes are not an image Pillow can read."""
    image = _pil(packages)
    return _UNREADABLE if image is None else (*_UNREADABLE, image.DecompressionBombError)


def data_url(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def normalize(data: bytes, mime: str, packages: Provisioner) -> tuple[bytes, str]:
    if mime in SUPPORTED:
        return data, mime
    if mime == "image/svg+xml":
        raise ImageError("This is an SVG, which vision models cannot read directly, and no SVG rasterizer is installed "
                         "(tried cairosvg, svglib, rsvg-convert, inkscape). Convert the SVG to PNG first — e.g. open "
                         "it in a browser and screenshot it — then re-run vision_analyze on the PNG.")
    image = _pil(packages)
    if image is not None:
        try:
            with image.open(io.BytesIO(data)) as img:
                converted = img if img.mode in ("RGB", "RGBA", "L") else img.convert("RGBA")
                out = io.BytesIO()
                converted.save(out, format="PNG")
            return out.getvalue(), "image/png"
        except unreadable(packages):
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


def crop(data: bytes, region: Any, packages: Provisioner) -> tuple[bytes, Crop]:
    image = _pil(packages)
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


def longest_side(data: bytes, packages: Provisioner) -> int | None:
    """The image's longer edge in pixels; None without Pillow or when it cannot be read."""
    image = _pil(packages)
    if image is None:
        return None
    try:
        with image.open(io.BytesIO(data)) as img:
            return max(img.width, img.height)
    except unreadable(packages):
        return None


def decodes(data: bytes, packages: Provisioner) -> bool:
    """Every frame of the image decodes (a valid header over a cut pixel stream does not); False
    without Pillow, since then nothing can tell."""
    image = _pil(packages)
    if image is None:
        return False
    try:
        with image.open(io.BytesIO(data)) as img:
            for frame in range(getattr(img, "n_frames", 1)):
                img.seek(frame)
                img.load()
    except unreadable(packages):
        return False
    return True


def shrink(data: bytes, mime: str, packages: Provisioner, budget: int = RESIZE_TARGET, *,
           max_side: int | None = None, jpeg: bool = False) -> tuple[str, Scale | None]:
    """A data URL within *budget* (and *max_side* pixels on its longer edge) when Pillow can make one:
    halve the dimensions (64 px floor) up to four times, JPEG walking quality 85/70/50 at each size
    (*jpeg*: a PNG too, which keeps a dense screenshot's text readable). Otherwise the best attempt
    (the caller checks the ceiling)."""
    raw = data_url(data, mime)
    side = longest_side(data, packages) if max_side is not None else None
    if len(raw) <= budget and (side is None or max_side is None or side <= max_side):
        return raw, None
    image = _pil(packages)
    if image is None:
        return raw, None
    try:
        img = image.open(io.BytesIO(data))
    except unreadable(packages):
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
