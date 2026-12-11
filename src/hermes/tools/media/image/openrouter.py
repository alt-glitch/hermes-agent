"""OpenRouter and the Nous Portal: an image-output chat model asked through `/chat/completions` with
`modalities: ["image", "text"]`; the first model that fails for a reason a fallback can fix
(unavailable, timed out, no image) hands over to the next of the default chain.

Credentials and base URL are the model layer's route for that provider (`OPENROUTER_API_KEY`, the
Nous login). Models served only by OpenRouter's separate Image API are refused by name: that surface
(per-model payloads and its live catalog) is not built here.
"""
from __future__ import annotations

import base64
import logging
from collections.abc import Mapping
from typing import Any

from hermes.model import AuthStore, RouteRequest, resolve
from hermes.tools.media.image.providers import Request, failure, save, success
from hermes.tools.net import DIRECT, Endpoints, Http, HttpError
from hermes.tools.registry.types import ToolContext
from hermes.tools.media.vision import source

logger = logging.getLogger(__name__)

CHAIN = ("openai/gpt-5.4-image-2", "google/gemini-3-pro-image")
_RATIOS = {"square": "1:1", "landscape": "16:9", "portrait": "9:16"}
_HEADERS = {"Content-Type": "application/json", "HTTP-Referer": "https://github.com/NousResearch/hermes-agent",
            "X-Title": "Hermes Agent"}
_DISPLAY = {"openrouter": "OpenRouter", "nous": "Nous Portal"}
_ENV = {"openrouter": "OPENROUTER_IMAGE_MODEL", "nous": "NOUS_IMAGE_MODEL"}
IMAGE_API_ONLY = frozenset({"google/gemini-3.1-flash-lite-image", "google/gemini-3.1-flash-image", "openai/gpt-image-2",
                            "openai/gpt-image-1-mini", "microsoft/mai-image-2.5", "microsoft/mai-image-2.5-pro",
                            "x-ai/grok-imagine-image-2.0", "krea/krea-2-medium", "krea/krea-2-medium-turbo",
                            "qwen/qwen-image-3-pro"})


def _chain(ctx: ToolContext, provider: str, model: str | None) -> list[str]:
    section = ctx.config.get("image_gen")
    section = section if isinstance(section, Mapping) else {}
    found = section.get(provider)
    scoped: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    for candidate in (model, ctx.environ.get(_ENV[provider]), scoped.get("model"), section.get("model")):
        if isinstance(candidate, str) and candidate.strip():
            return [candidate.strip()]
    return list(CHAIN)


def _part(ref: str, ctx: ToolContext) -> str | None:
    if ref.startswith(("http://", "https://", "data:")):
        return ref
    try:
        media = source.resolve(ref, ctx)
    except source.SourceError:
        return None
    return f"data:{media.mime};base64,{base64.b64encode(media.data).decode('ascii')}"


def generate(ctx: ToolContext, r: Request, provider: str, endpoints: Endpoints = DIRECT) -> dict[str, Any]:
    display = _DISPLAY[provider]
    try:
        route = resolve(RouteRequest(provider=provider, model=CHAIN[0]), ctx.environ,
                        auth=AuthStore.at(ctx.home.path).read())
        key, base = route.api_key.value, endpoints.url(route.endpoint.url.rstrip("/"))
    except Exception as error:
        return failure(f"Could not resolve {display} credentials: {error}", "missing_api_key", provider, r, prompt="")
    if not key or not base:
        return failure(f"No {display} credentials found. Configure {display} in `hermes tools` → Image Generation.",
                       "missing_api_key", provider, r, prompt="")
    content: list[dict[str, Any]] = [{"type": "text", "text": r.prompt}]
    content += [{"type": "image_url", "image_url": {"url": part}} for ref in r.sources[:3]
                if (part := _part(ref, ctx)) is not None]
    chain = _chain(ctx, provider, r.model)
    outcome: dict[str, Any] = {}
    for i, model in enumerate(chain):
        if provider == "openrouter" and model in IMAGE_API_ONLY:
            return failure(f"Model '{model}' is served by the OpenRouter Image API, which this build does not "
                           "speak yet; pick a chat image model.", "model_access", provider, r, model)
        outcome, retry = _chat(ctx, r, provider, model, base, key, content)
        if outcome.get("success") or retry is None or i == len(chain) - 1:
            return outcome
        logger.info("%s model %s %s; retrying with fallback %s", provider, model, retry, chain[i + 1])
    return outcome


def _chat(ctx: ToolContext, r: Request, provider: str, model: str, base: str, key: str,
          content: list[dict[str, Any]]) -> tuple[dict[str, Any], str | None]:
    display = _DISPLAY[provider]
    body = {"model": model, "modalities": ["image", "text"], "messages": [{"role": "user", "content": content}],
            "image_config": {"aspect_ratio": _RATIOS.get(r.aspect, "1:1")}}
    try:
        reply = Http(ctx.environ, cancel=ctx.cancel, timeout=300.0).post(
            f"{base}/chat/completions", json_body=body, headers={"Authorization": f"Bearer {key}", **_HEADERS}).json()
    except HttpError as error:
        detail = error.json()
        message = (detail.get("error", {}).get("message") if isinstance(detail, dict)
                   and isinstance(detail.get("error"), dict) else None) or error.text()[:300]
        if model.startswith("openai/") and (error.status in (402, 403, 404) or any(
                s in message.lower() for s in ("no endpoints", "no allowed", "not a valid model", "data policy"))):
            return failure(f"{display} can't reach image model '{model}' ({error.status}) — enable OpenAI image access "
                           f"in your {display} account, or set {_ENV[provider]}={CHAIN[1]}.", "model_access",
                           provider, r, model), "unavailable"
        return failure(f"{display} image generation failed ({error.status}): {message}", "api_error", provider, r,
                       model), None
    except TimeoutError:
        return failure(f"{display} image generation timed out (300s)", "timeout", provider, r, model), "timed out"
    images = [i.get("image_url", {}).get("url", "").strip() for c in reply.get("choices") or []
              for i in (c.get("message") or {}).get("images") or [] if isinstance(i, dict)]
    images = [u for u in images if u]
    if not images:
        return failure(f"{display} returned no image. Ensure the model '{model}' supports image output.",
                       "empty_response", provider, r, model), "returned no image"
    first = images[0]
    try:
        if first.startswith("data:"):
            path = str(save(ctx, base64.b64decode(first.split(",", 1)[1] if "," in first else ""), f"{provider}_gen"))
        else:
            from hermes.tools.media.image.providers import materialize
            path = materialize(ctx, {"url": first}, f"{provider}_gen") or first
    except Exception as error:
        return failure(f"Could not save generated image: {error}", "io_error", provider, r, model), None
    return success(path, model, r, provider), None
