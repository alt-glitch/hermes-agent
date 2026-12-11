"""vision_analyze where the model sees pictures itself: the image goes into the conversation.

No side model reads it. The result carries the picture (`ToolOutcome.parts`) beside a short text, and
its text alone (`content`) for any reader that takes no pictures. A picture stays in the conversation
and is sent again with every later request, so it is sized for that: at most
`vision.embed_target_bytes` (256 KB by default) and 1568 px on its longer edge, re-encoded as JPEG
when it must shrink. Two guards against loading the same pixels twice: an image the user attached to
this very message is not loaded again (a `region` crop still is), and `vision.max_calls_per_image`
caps how often one image is loaded per conversation (0, the default, is no cap).
"""

import hashlib
import json
import logging
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.tools.media.vision import pixels
from hermes.tools.media.vision import source as _source
from hermes.tools.registry.types import Status, ToolContext, ToolOutcome
from hermes.tools.specs import availability

logger = logging.getLogger(__name__)

MAX_SIDE = 1568
EMBED_DEFAULT, EMBED_MIN, EMBED_MAX = 256 * 1024, 64 * 1024, 4 * 1024 * 1024
LOADED = "Image loaded into your context — you can see it natively now. Use your built-in vision to answer the user."
ALREADY = ("This image is already attached natively to the current user message — you can see it now. Answer with "
           "your built-in vision; pass a `region` to zoom into part of it.")
REFUSED = ("vision_analyze refused: this image has already been loaded into context {count} time(s) in this session "
           "(region crops of the same file count too), and every native load re-sends the full image on each later "
           "API call. Answer from what you can already see, or ask the user. (vision.max_calls_per_image = {cap}; "
           "0 = unlimited)")
_STATE = "vision_embeds"


def _error(message: str) -> str:
    return json.dumps({"error": message, "success": False}, ensure_ascii=False)


@dataclass
class Embeds:
    """How often each image was loaded into one conversation."""

    counts: dict[str, int] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def reserve(self, key: str, cap: int) -> int | None:
        """Count one load against *cap* (one step, so a parallel round on one image cannot all pass);
        the count already spent when the cap refuses it, else None."""
        with self.lock:
            count = self.counts.get(key, 0)
            if cap > 0 and count >= cap:
                return count
            self.counts[key] = count + 1
            return None

    def release(self, key: str) -> None:
        with self.lock:
            if self.counts.get(key, 0) > 1:
                self.counts[key] -= 1
            else:
                self.counts.pop(key, None)


def _embeds(ctx: ToolContext) -> Embeds:
    found = ctx.state.extra.get(_STATE)
    return found if isinstance(found, Embeds) else ctx.state.extra.setdefault(_STATE, Embeds())


def key(source: str) -> str:
    """One image's identity whatever spelling names it: a file by its resolved path, a URL without
    its fragment, a data URL by its digest. A region of an image is the same image."""
    if source.startswith("data:"):
        return "data:" + hashlib.sha256(source.encode("utf-8", "ignore")).hexdigest()[:32]
    bare = source.split("#", 1)[0].removeprefix("file://")
    return "url:" + bare if "://" in bare else "file:" + str(Path(bare).expanduser().resolve())


def _setting(ctx: ToolContext, name: str) -> Any:
    vision = availability.section(ctx, "vision")
    return vision.get(name) if isinstance(vision, Mapping) else None


def embed_target(ctx: ToolContext) -> int:
    raw = _setting(ctx, "embed_target_bytes")
    if raw is None or isinstance(raw, bool):
        return EMBED_DEFAULT
    try:
        return min(max(int(raw), EMBED_MIN), EMBED_MAX)
    except (TypeError, ValueError, OverflowError):
        return EMBED_DEFAULT


def repeat_cap(ctx: ToolContext) -> int:
    raw = _setting(ctx, "max_calls_per_image")
    if raw is None or raw == "" or isinstance(raw, bool):
        return 0
    try:
        return max(int(raw), 0)
    except (TypeError, ValueError):
        return 0


def reserve(ctx: ToolContext, source: str) -> bool:
    """Count one load of *source* into this conversation; False when `vision.max_calls_per_image` is
    already spent on it."""
    return _embeds(ctx).reserve(key(source), repeat_cap(ctx)) is None


def analyze(args: Mapping[str, Any], ctx: ToolContext) -> str | ToolOutcome:
    source, question, region = args.get("image_url", ""), args.get("question", ""), args.get("region")
    if not isinstance(source, str) or not source.strip():
        return _error("image_url is required")
    if region is None and key(source) in {key(seen) for seen in ctx.turn_images}:
        return json.dumps({"success": True, "already_in_context": True, "message": ALREADY})
    embeds, cap, image = _embeds(ctx), repeat_cap(ctx), key(source)
    if (spent := embeds.reserve(image, cap)) is not None:
        return _error(REFUSED.format(count=spent, cap=cap))
    loaded = False
    try:
        outcome = _load(source, question, region, ctx)
        loaded = True
        return outcome
    except _Failed as failed:
        return _error(str(failed))
    except pixels.unreadable(ctx.packages) as error:
        logger.warning("Native vision fast path failed: %s", error)
        return _error(f"Native vision failed: {error}")
    finally:
        if not loaded:
            embeds.release(image)


class _Failed(Exception):
    """The load did not happen; the message is the model's to read."""


def _load(source: str, question: Any, region: Any, ctx: ToolContext) -> ToolOutcome:
    if ctx.cancel.is_set:
        raise _Failed("Interrupted")
    try:
        media = _source.resolve(source, ctx)
        data, mime = pixels.normalize(media.data, media.mime, ctx.packages)
        offset = None
        if region is not None:
            data, offset = pixels.crop(data, region, ctx.packages)
            mime = "image/png"
    except (_source.SourceError, pixels.ImageError) as error:
        raise _Failed(str(error)) from error
    url, scale = embed(data, mime, ctx)
    if len(url) > pixels.MAX_BASE64:
        raise _Failed(too_large(url))
    text = LOADED
    if isinstance(question, str) and question.strip():
        text += f"\n\nQuestion: {question.strip()}"
    if note := pixels.scale_note(scale, offset):
        text += f"\n\nNote: {note}"
    summary = f"Image attached natively for the main model ({len(data) / 1024:.1f} KB). Answer using built-in vision."
    return ToolOutcome(summary, Status.OK, ({"type": "text", "text": text},
                                            {"type": "image_url", "image_url": {"url": url}}))


def embed(data: bytes, mime: str, ctx: ToolContext) -> tuple[str, pixels.Scale | None]:
    """*data* as the data URL a conversation keeps: within `vision.embed_target_bytes` and `MAX_SIDE`
    pixels, re-encoded as JPEG when it must shrink (the best attempt when it cannot)."""
    url, target = pixels.data_url(data, mime), embed_target(ctx)
    if len(url) > target or (pixels.longest_side(data, ctx.packages) or 0) > MAX_SIDE:
        return pixels.shrink(data, mime, ctx.packages, target, max_side=MAX_SIDE, jpeg=True)
    return url, None


def too_large(url: str) -> str:
    return (f"Image too large for vision API: base64 payload is {len(url) / (1024 * 1024):.1f} MB (limit "
            f"{pixels.MAX_BASE64 / (1024 * 1024):.0f} MB) even after resizing. Run `hermes pm repair` to restore "
            "Pillow for auto-resize, or compress the image manually.")
