"""Pixel work on an image before a model reads it: formats the vision APIs refuse re-encoded as PNG, and a
region cropped at full resolution (a payload over a provider's ceiling is downscaled by `hermes.model.pixels`).

Pillow ships with Hermes. Import it on the first pixel operation and keep
the repair diagnostic for a damaged installation.
"""

import io
from dataclasses import dataclass
from typing import Any

from hermes.model.pixels import Scale, pillow

SUPPORTED = frozenset({"image/jpeg", "image/png", "image/gif", "image/webp"})
MAX_BASE64 = 20 * 1024 * 1024
RESIZE_TARGET = 5 * 1024 * 1024


class ImageError(ValueError):
    """The message is the model's to read."""


@dataclass(frozen=True, slots=True)
class Crop:
    x: int
    y: int


def normalize(data: bytes, mime: str) -> tuple[bytes, str]:
    if mime in SUPPORTED:
        return data, mime
    if mime == "image/svg+xml":
        raise ImageError("This is an SVG, which vision models cannot read directly, and no SVG rasterizer is installed "
                         "(tried cairosvg, svglib, rsvg-convert, inkscape). Convert the SVG to PNG first — e.g. open "
                         "it in a browser and screenshot it — then re-run vision_analyze on the PNG.")
    image = pillow()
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
    image = pillow()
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


def decodes(data: bytes) -> bool:
    """Every frame of the image decodes (a valid header over a cut pixel stream does not); False
    without Pillow, since then nothing can tell."""
    image = pillow()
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
