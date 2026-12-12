"""FAL video families and an optional, best-effort SeedVR upscale of the completed video."""

import http.client
from dataclasses import replace

from hermes.core.json import JsonObject, as_object, as_str
from hermes.tools.media import fal_queue
from hermes.tools.media.image.fal import fit_inline
from hermes.tools.media.video import shapes
from hermes.tools.net import Endpoints, HttpError, TooLarge
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs.video_models import Family, families

_NO_BACKEND = ("No FAL backend available. Either set FAL_KEY (run `hermes tools` → Video Generation → FAL to "
               "configure) or sign in to Nous (`hermes setup`) for managed gateway access.")
_UPSCALE = "fal-ai/seedvr/upscale/video"
_FAILURES = (HttpError, OSError, http.client.HTTPException, ValueError, TooLarge, fal_queue.Interrupted)


def payload(family: Family, request: shapes.Generation) -> JsonObject:
    resolution = family.resolution_aliases.get(request.resolution.lower(), request.resolution)
    duration = family.duration(request.duration, resolution)
    result: JsonObject = {"prompt": request.prompt}
    if request.image_url:
        result[family.image_param_key] = request.image_url
    if request.seed is not None and family.seed:
        result["seed"] = request.seed
    if request.aspect_ratio in family.aspect_ratios:
        result["aspect_ratio"] = request.aspect_ratio
    if resolution in family.resolutions:
        result["resolution"] = resolution
    if duration is not None:
        result["duration"] = duration if family.duration_int else f"{duration}{family.duration_suffix}"
    if family.audio and request.audio is not None:
        result[family.audio_param_key] = request.audio
    if family.negative and request.negative_prompt:
        result["negative_prompt"] = request.negative_prompt
    if request.image_url:
        for key in family.image_drop_keys:
            result.pop(key, None)
    return {**family.static_payload, **result}


def _url(body: JsonObject) -> str | None:
    value = body.get("video")
    return as_str(value.get("url")) if isinstance(value, dict) else as_str(value)


def _upscale(queue: fal_queue.Queue, url: str, original: fal_queue.Result) -> str | None:
    params: JsonObject = {"video_url": url, "upscale_mode": "factor", "upscale_factor": 2}
    if queue.managed:
        if not original.request_id:
            return None
        params["source_request_id"] = original.request_id
    try:
        return _url(queue.run(_UPSCALE, params).body)
    except _FAILURES:
        queue.http.cancel.check()
        return None


def generate(ctx: ToolContext, request: shapes.Generation, endpoints: Endpoints) -> JsonObject:
    try:
        queue = fal_queue.queue(ctx, endpoints, "video_gen", _NO_BACKEND)
    except ValueError as error:
        return shapes.failure(str(error), "auth_required", "fal", prompt=request.prompt)
    if request.image_url:
        request = replace(request, image_url=fit_inline([request.image_url], ctx.packages)[0])
    family = families()[request.model]
    endpoint = family.image_endpoint if request.image_url else family.text_endpoint
    body = payload(family, request)
    try:
        result = queue.run(endpoint, body)
    except _FAILURES as error:
        ctx.cancel.check()
        detail = f"HTTP {error.status}" if isinstance(error, HttpError) else str(error)
        return shapes.failure(f"FAL video generation failed: {detail}", "api_error", "fal", model=request.model,
                              prompt=request.prompt, aspect_ratio=request.aspect_ratio)
    if not (url := _url(result.body)):
        return shapes.failure("FAL returned no video URL in response", "empty_response", "fal",
                              model=request.model, prompt=request.prompt)
    upscaled = _upscale(queue, url, result) if request.upscale else None
    extra: JsonObject = {"endpoint": endpoint, "upscaled": bool(upscaled)}
    if upscaled:
        extra["upscale_factor"] = 2
    video = as_object(result.body.get("video")) or {}
    for key in (("content_type",) if upscaled else ("file_size", "content_type")):
        if video.get(key):
            extra[key] = video[key]
    return shapes.success(upscaled or url, request.model, request.prompt, "image" if request.image_url else "text",
                          request.aspect_ratio if "aspect_ratio" in body else "",
                          family.duration(request.duration, as_str(body.get("resolution")) or ""), "fal", extra)
