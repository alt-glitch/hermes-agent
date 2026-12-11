"""The images an MCP tool returned, handed to a model that sees pictures in a tool result.

The images are saved under the media cache either way (`MEDIA:<path>` in the text, for sharing and
full-resolution reads). Where `ToolContext.pictures` says the model sees them, up to four of the
first sixteen go into the result as pictures, each sized like any picture the conversation keeps
(`hermes.tools.vision.embed`); one that cannot be decoded whole, cannot be made small enough, or
was already loaded `vision.max_calls_per_image` times stays a path. Each attached picture's
downscale note and each refusal follow the text.
"""
from __future__ import annotations

import json
from pathlib import Path

from hermes.tools.types import ImagePart, Status, TextPart, ToolContext, ToolOutcome

MAX_ATTACHED = 4
CANDIDATES = 16
HEADER = "The image(s) from this call are attached — inspect them with your native vision."


def attach(text: str, paths: list[str], ctx: ToolContext) -> str | ToolOutcome:
    """*text* as it is, or with this call's images beside it."""
    from hermes.tools.vision import MAX_SIDE, reserve
    from hermes.tools.vision._image import MAX_BASE64

    attached: list[ImagePart] = []
    notes = ""
    for path in paths[:CANDIDATES]:
        if len(attached) >= MAX_ATTACHED:
            break
        prepared = _part(Path(path), ctx, MAX_SIDE, MAX_BASE64)
        if prepared is None:
            continue
        url, note = prepared
        if not reserve(ctx, url):
            notes += f"\n- MEDIA:{path}: not attached; this image is already in context (vision.max_calls_per_image)."
            continue
        attached.append(ImagePart(url))
        if note:
            notes += f"\n- MEDIA:{path}: {note}"
    if not attached:
        return _noted(text, notes) if notes else text
    return ToolOutcome(text, Status.OK, (TextPart(text), TextPart(HEADER + notes), *attached))


def _part(saved: Path, ctx: ToolContext, max_side: int, ceiling: int) -> tuple[str, str | None] | None:
    from hermes.tools.vision import embed
    from hermes.tools.vision._image import ImageError, decodes, longest_side, normalize, scale_note
    from hermes.tools.vision._native import embed_target
    from hermes.tools.vision._source import sniff

    try:
        raw = saved.read_bytes()
        mime = sniff(raw)
        if mime is None:
            return None
        data, mime = normalize(raw, mime, ctx.packages)
    except (OSError, ImageError):
        return None
    if not decodes(data, ctx.packages):
        return None
    url, scale = embed(data, mime, ctx)
    side = max(scale.new) if scale is not None else longest_side(data, ctx.packages) or 0
    if side > max_side or len(url) > min(embed_target(ctx), ceiling):
        return None
    return url, scale_note(scale, None)


def _noted(text: str, notes: str) -> str:
    try:
        payload = json.loads(text)
        payload["result"] = f"{payload.get('result') or ''}{notes}"
        return json.dumps(payload, ensure_ascii=False)
    except (TypeError, ValueError, AttributeError):
        return text + notes
