"""vision_analyze: the auxiliary vision model describes the image and answers the question (where the
model sees pictures itself, `in_conversation` hands it the image instead).

The route is the side task `vision` of the profile's model config (`auxiliary.vision.provider` /
`.model` / `.base_url`, else the main provider with its side-task model; `AUXILIARY_VISION_MODEL`
names the model when config does not). The image goes at full resolution first; over the 20 MB
ceiling, or when the provider rejects its size, it is downscaled and sent again. An empty answer
(a reasoning-only reply) is asked for once more.
"""

import dataclasses
import json
import logging
from collections.abc import Callable, Mapping
from typing import Any

from hermes.core.scalars import parse_float
from hermes.core.units import Seconds, seconds
from hermes.model import (
    AuthStore,
    ChatRequest,
    ModelError,
    RouteError,
    RouteRequest,
    auxiliary_request,
    complete,
    resolve,
)
from hermes.model.pixels import data_url, shrink
from hermes.tools.media.vision import in_conversation, pixels
from hermes.tools.media.vision import source as _source
from hermes.tools.registry.types import ToolContext, ToolOutcome
from hermes.tools.specs import availability

logger = logging.getLogger(__name__)

TIMEOUT = seconds(120.0)
NO_FLOOR = seconds(0.0)
PROMPT = "Fully describe and explain everything about this image, then answer the following question:\n\n{question}"
_SIZE_HINTS = ("too large", "payload", "413", "content_too_large", "request_too_large", "exceeds", "size limit")
_BILLING = ("402", "insufficient", "payment required", "credits", "billing")
_RULES = (
    (_BILLING, "Insufficient credits or payment required. Please top up your API provider account and try again. "
               "Error: {e}"),
    (("does not support", "not support image", "content_policy", "multimodal", "unrecognized request argument",
      "image input"), "{model} does not support vision or our request was not accepted by the server. Error: {e}"),
    (("invalid_request", "image_url"), "The vision API rejected the image. This can happen when the image is in an "
                                       "unsupported format, corrupted, or still too large after auto-resize. Try a "
                                       "smaller JPEG/PNG and retry. Error: {e}"),
)

Ask = Callable[[list[dict[str, Any]]], str]


def _aux_model(ctx: ToolContext) -> str | None:
    aux = availability.section(ctx, "auxiliary").get("vision")
    model = aux.get("model") if isinstance(aux, dict) else None
    if model is not None and str(model).strip():
        return str(model).strip()
    return availability.env(ctx, "AUXILIARY_VISION_MODEL") or None


def side_model(ctx: ToolContext, pick: Callable[[ToolContext], str | None] = _aux_model, *,
               default_timeout: Seconds = TIMEOUT, min_timeout: Seconds = NO_FLOOR) -> Ask:
    """One call to the `vision` side task's model, reading its answer (else its reasoning). *pick* names
    the model (None: the side task's own); `auxiliary.vision.timeout`, else *default_timeout*, never under
    *min_timeout* (a video takes the model longer than a picture)."""
    config = ctx.config.data if isinstance(ctx.config.data, Mapping) else {}
    agent = config.get("agent") if isinstance(config.get("agent"), Mapping) else None
    main = RouteRequest.from_section(config.get("model"), agent, config=config)
    request = auxiliary_request(config, "vision", main)
    if (model := pick(ctx)) is not None:
        request = dataclasses.replace(request, model=model)
    aux = availability.section(ctx, "auxiliary").get("vision")
    aux = aux if isinstance(aux, dict) else {}
    timeout = seconds(max(parse_float(aux.get("timeout"), default_timeout), min_timeout))
    temperature = parse_float(aux.get("temperature"), 0.1)

    def ask(messages: list[dict[str, Any]]) -> str:
        route = resolve(request, ctx.environ, auth=AuthStore.at(ctx.home.path).read())
        turn = complete(route, ChatRequest(tuple(messages), (), temperature=temperature, timeout=timeout),
                        ctx.environ, cancel=ctx.cancel)
        return (turn.text or "").strip() or (turn.reasoning or "").strip()
    return ask


def _result(**fields: Any) -> str:
    return json.dumps(fields, indent=2, ensure_ascii=False)


def vision_analyze(args: Mapping[str, Any], ctx: ToolContext) -> str | ToolOutcome:
    """Where the model sees pictures in a tool result the image is handed to it (`in_conversation`); elsewhere
    the side model describes it."""
    if ctx.pictures:
        return in_conversation.analyze(args, ctx)
    return analyze(args, ctx, side_model(ctx))


def analyze(args: Mapping[str, Any], ctx: ToolContext, ask: Ask) -> str:
    source, question, region = args.get("image_url", ""), args.get("question", ""), args.get("region")
    prompt = PROMPT.format(question=question if isinstance(question, str) else str(question or ""))
    model = _aux_model(ctx)
    if ctx.cancel.is_set:
        return json.dumps({"error": "Interrupted", "success": False})
    try:
        analysis, note = _describe(str(source or ""), region, prompt, ctx, ask)
    except Exception as error:
        logger.error("Error analyzing image: %s", error, exc_info=True)
        text = str(error).lower()
        template = next((tpl for hints, tpl in _RULES if any(h in text for h in hints)),
                        "There was a problem with the request and the image could not be analyzed. Error: {e}")
        return _result(success=False, error=f"Error analyzing image: {error!s}",
                       analysis=template.format(e=error, model=model))
    analysis = analysis or "There was a problem with the request and the image could not be analyzed."
    if note:
        return _result(success=True, analysis=f"[{note}] {analysis}", scale_note=note)
    return _result(success=True, analysis=analysis)


def _describe(source: str, region: Any, prompt: str, ctx: ToolContext, ask: Ask) -> tuple[str, str | None]:
    try:
        media = _source.resolve(source, ctx)
        data, mime = pixels.normalize(media.data, media.mime)
        offset = None
        if region is not None:
            data, offset = pixels.crop(data, region)
            mime = "image/png"
    except (_source.SourceError, pixels.ImageError) as error:
        raise ValueError(str(error)) from error
    url, scale = data_url(data, mime), None
    if len(url) > pixels.MAX_BASE64:
        url, scale = shrink(data, mime, pixels.RESIZE_TARGET)
        if len(url) > pixels.MAX_BASE64:
            raise ValueError(in_conversation.too_large(url))
    messages = [{"role": "user", "content": [{"type": "text", "text": prompt},
                                             {"type": "image_url", "image_url": {"url": url}}]}]
    try:
        answer = ask(messages)
    except (ModelError, RouteError) as error:
        if not (_size_error(error) and len(url) > pixels.RESIZE_TARGET):
            raise
        url, scale = shrink(data, mime, pixels.RESIZE_TARGET)
        messages[0]["content"][1]["image_url"]["url"] = url
        answer = ask(messages)
    if not answer:
        logger.warning("Vision LLM returned empty content, retrying once")
        answer = ask(messages)
    return answer, pixels.scale_note(scale, offset)


def _size_error(error: Exception) -> bool:
    text = str(error).lower()
    return any(h in text for h in (*_SIZE_HINTS, "image_url", "invalid_request"))
