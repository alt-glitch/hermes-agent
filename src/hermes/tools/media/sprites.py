"""Generate pet artwork through the profile's image providers and pack it in the Petdex sheet layout."""

import base64
import io
import json
from collections.abc import Iterator
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

from hermes.core.config.store import Config
from hermes.tools.media.image import krea as _krea
from hermes.tools.media.image import sprite_image
from hermes.tools.registry.types import ToolContext

PROVIDERS = ("openai", "openai-codex", "openrouter", "nous", "krea")
LOOKS = ("soft and round", "sleek and playful", "chunky and bold", "small with oversized expressive eyes")
# The left-facing run in row two mirrors row one. Six frames fit both desktop and terminal players.
ACTIONS = {0: "idle breathing and blinking", 1: "running towards the right", 3: "waving hello",
           4: "jumping up and landing", 5: "looking disappointed", 6: "waiting impatiently",
           7: "working energetically", 8: "inspecting something carefully"}
_BACKDROP = (" Use a flat solid pure magenta (#ff00ff) background with no shadows or scenery. "
             "Never use magenta on the character. No lettering, borders, dividers or labels.")


class SpriteError(Exception):
    """A public diagnostic, never a raw provider response."""


def configuration(source: Config, provider: str) -> Config:
    """Override the route for this request only. Models from another route can reject image edits."""
    data = source.to_dict()
    section = data.get("image_gen")
    section = section if isinstance(section, dict) else {}
    model = section.get("model")
    if not (provider == "nous" and section.get("provider") in (None, "nous")
            and isinstance(model, str) and model in _krea.MODELS):
        section.pop("model", None)
    section["provider"] = provider
    data["image_gen"] = section
    return Config(data, {**source.user, "image_gen": section})

def _decode(raw: bytes) -> Image.Image:
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as source:
            if source.width * source.height > 16_777_216:
                raise SpriteError("Image exceeds 16 megapixels.")
            return ImageOps.exif_transpose(source).convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise SpriteError("Could not read the image. Use a PNG, JPEG or WebP file.") from None


def _encode(image: Image.Image, fmt: str = "PNG") -> str:
    data = io.BytesIO()
    image.info.clear()
    image.save(data, fmt, quality=93)
    return base64.b64encode(data.getvalue()).decode("ascii")


def reference(value: str) -> str:
    if not value:
        return ""
    if len(value) > 8 * 1024 * 1024:
        raise SpriteError("Choose a reference image of at most 6 MiB.")
    try:
        image = _decode(base64.b64decode(value, validate=True))
    except ValueError:
        raise SpriteError("Invalid reference image.") from None
    image.thumbnail((1024, 1024))
    return _encode(image)


def _draw(ctx: ToolContext, prompt: str, ref: str, *, sheet: bool = False) -> Image.Image:
    ctx.cancel.check()
    result = json.loads(sprite_image(ctx, prompt + _BACKDROP, ref, "landscape" if sheet else "square"))
    ctx.cancel.check()
    if not result.get("success"):
        kind = result.get("error_type")
        if kind == "krea_unavailable":
            raise SpriteError("This Nous model needs the Krea gateway. Check your login or select another provider.")
        if kind in ("auth_required", "missing_api_key", "authentication_error"):
            raise SpriteError("Sign in or add a key for the selected image provider in Settings.")
        raise SpriteError("The provider declined the image request. Check credentials, credits and image edit support.")
    path = Path(result.get("image") or "")
    cache = ctx.home.path / "cache" / "generated" / "images"
    if path.parent != cache.resolve() or path.is_symlink() or not path.is_file() or path.stat().st_size > 20 << 20:
        raise SpriteError("The provider returned no usable cached image.")
    return _decode(path.read_bytes())


def _cutout(image: Image.Image) -> Image.Image:
    red, green, blue, alpha = image.split()
    # A saturated magenta matte is robust to lossy compression and leaves white details intact.
    chroma = ImageChops.subtract(ImageChops.darker(red, blue), green)
    image.putalpha(ImageChops.multiply(alpha, chroma.point(lambda v: 0 if v > 110 else 255)))
    box = image.getbbox()
    if box is None:
        raise SpriteError("The provider returned an empty frame.")
    if box == (0, 0, *image.size) and image.getchannel("A").getextrema()[0] == 255:
        raise SpriteError("Could not isolate the character from the background.")
    return image.crop(box)


def drafts(ctx: ToolContext, concept: str, style: str, ref: str) -> Iterator[str]:
    for look in LOOKS:
        prompt = (f"Draw one {style} desktop pet: {concept}. Make it {look}. "
                  "Centered full body with space on all sides and a clear silhouette.")
        image = _cutout(_draw(ctx, prompt, ref))
        image.thumbnail((384, 384), Image.Resampling.LANCZOS)
        yield _encode(image)


def _frames(image: Image.Image) -> Iterator[Image.Image]:
    for i in range(6):
        x, y = i % 3, i // 3
        yield _cutout(image.crop((image.width*x//3, image.height*y//2,
                                  image.width*(x+1)//3, image.height*(y+1)//2)))


def animate(ctx: ToolContext, draft: str) -> Iterator[str]:
    atlas = Image.new("RGBA", (1536, 1872))
    for row, action in ACTIONS.items():
        prompt = (f"Animate this exact character {action}. Draw six successive poses for a looping animation "
                  "in a strict grid of three equal columns by two equal rows, in reading order. "
                  "One full body centered in each cell, same scale, 10% padding, no overlap.")
        frames = list(_frames(_draw(ctx, prompt, draft, sheet=True)))
        scale = min(180 / max(f.width for f in frames), 196 / max(f.height for f in frames))
        for i, frame in enumerate(frames):
            size = max(1, round(frame.width * scale)), max(1, round(frame.height * scale))
            frame = frame.resize(size, Image.Resampling.LANCZOS)
            x, y = i*192 + (192-frame.width)//2, (row+1)*208 - frame.height - 6
            atlas.paste(frame, (x, y))
            if row == 1:
                atlas.paste(ImageOps.mirror(frame), (x, y+208))
        yield _encode(atlas, "WEBP") if row == 8 else ""
