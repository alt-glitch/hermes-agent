"""OpenAI gpt-image-2 over the ChatGPT/Codex OAuth login: the Codex backend's native
`images/generations` and `images/edits` (JSON; sources go inline as `data:` URLs), the route the
official Codex client takes. No API key and no chat model in between.

The token and the host come from one resolution (the model layer's `openai-codex` route), so a
token only ever goes to the host it belongs to. The backend does not enforce model, quality or size,
so the result reports what came back (`reported_quality`, `reported_size`, `pixel_size`) beside
what was asked.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import struct
import time
import uuid
from collections.abc import Mapping
from typing import Any

from hermes.core.endpoint import Endpoint
from hermes.model import AuthStore, RouteRequest, resolve
from hermes.model.credentials import jwt_expiry
from hermes.tools.files.paths import read_block_error
from hermes.tools.files.paths import resolve as resolve_path
from hermes.tools.media.image.providers import SIZES, Request, failure, save, success
from hermes.tools.net import Blocked, Http, HttpError, UrlPolicy
from hermes.tools.registry.types import ToolContext
from hermes.tools.media.vision import source

logger = logging.getLogger(__name__)

TIERS = {"gpt-image-2-low": "low", "gpt-image-2-medium": "medium", "gpt-image-2-high": "high"}
DEFAULT = "gpt-image-2-medium"
NO_AUTH = ("No Codex/ChatGPT OAuth credentials available. Run `hermes auth add openai-codex` (or `hermes setup` → "
           "Codex) to sign in.")
_MAX_SOURCES, _MAX_BYTES = 16, 25 * 1024 * 1024
_RASTER = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})   # what images/edits accepts


class BadInput(ValueError):
    pass


def credential(ctx: ToolContext) -> tuple[str, str] | None:
    """`(token, base_url)` of the Codex login, or None without a live token."""
    try:
        route = resolve(RouteRequest(provider="openai-codex", model="gpt-image-2"), ctx.environ,
                        auth=AuthStore.at(ctx.home.path).read())
    except Exception as error:
        logger.debug("Could not resolve Codex credential: %s", error)
        return None
    token = route.api_key.value.strip()
    expiry = jwt_expiry(token) if token else None
    if not token or (expiry is not None and expiry < time.time()):
        return None
    return token, route.endpoint.url.rstrip("/")


def _tier(ctx: ToolContext) -> str:
    image_gen = ctx.config.get("image_gen")
    image_gen = image_gen if isinstance(image_gen, Mapping) else {}
    scoped = image_gen.get("openai-codex")
    for candidate in (ctx.environ.get("OPENAI_IMAGE_MODEL"), scoped.get("model") if isinstance(scoped, Mapping)
                      else None, image_gen.get("model")):
        if isinstance(candidate, str) and candidate in TIERS:
            return candidate
    return DEFAULT


def generate(ctx: ToolContext, r: Request) -> dict[str, Any]:
    if not r.prompt:
        return failure("Prompt is required and must be a non-empty string", "invalid_argument", "openai-codex", r,
                       prompt="")
    found = credential(ctx)
    if found is None:
        return failure(NO_AUTH, "auth_required", "openai-codex", r, prompt="")
    token, base = found
    tier = _tier(ctx)
    size, quality = SIZES.get(r.aspect, SIZES["square"]), TIERS[tier]
    try:
        images = [{"image_url": _input_image(ctx, ref)} for ref in r.sources[:_MAX_SOURCES]]
    except Exception as error:
        return failure(f"Invalid image input for Codex image editing: {error}", "invalid_image_input",
                       "openai-codex", r, tier)
    body: dict[str, Any] = {"prompt": r.prompt, "model": "gpt-image-2", "n": 1, "quality": quality, "size": size,
                            "background": "opaque"}
    if images:
        body["images"] = images
    try:
        reply, request_id = _post(ctx, token, base, "images/edits" if images else "images/generations", body)
    except Exception as error:
        logger.debug("Codex image generation failed", exc_info=True)
        return failure(f"OpenAI image generation via Codex auth failed: {error}", "api_error", "openai-codex", r, tier)
    data = reply.get("data")
    b64 = data[0].get("b64_json") if isinstance(data, list) and data and isinstance(data[0], dict) else None
    if not isinstance(b64, str) or not b64:
        return failure("Codex images API response contained no image data", "empty_response", "openai-codex", r, tier)
    try:
        raw = base64.b64decode(b64)
        path = save(ctx, raw, f"openai_codex_{tier}")
    except Exception as error:
        return failure(f"Could not save image to cache: {error}", "io_error", "openai-codex", r, tier)
    return success(str(path), tier, r, "openai-codex", "image" if images else "text", {
        "size": size, "quality": quality, "input_image_count": len(images), "requested_size": size,
        "pixel_size": _png_size(raw), "reported_quality": reply.get("quality"), "reported_size": reply.get("size"),
        "imagegen_request_id": request_id})


def _post(ctx: ToolContext, token: str, base: str, path: str, body: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    """The backend's JSON answer and its correlation id (`x-codex-imagegen-request-id`, for support)."""
    headers = {**identity(token, base), "Authorization": f"Bearer {token}", "Content-Type": "application/json",
               "x-codex-image-turn-id": str(uuid.uuid4())}
    try:
        response = Http(ctx.environ, cancel=ctx.cancel, timeout=300.0).post(f"{base}/{path}", json_body=body,
                                                                           headers=headers)
    except HttpError as error:
        raise RuntimeError(f"Codex images API returned HTTP {error.status}: {_summary(error.text())}") from error
    answer = response.json()
    if not isinstance(answer, dict):
        raise RuntimeError("Codex images API returned a non-object body")
    return answer, response.headers.get("x-codex-imagegen-request-id")


def identity(token: str, base: str) -> dict[str, str]:
    """Who calls: Hermes on OpenAI's own Codex host, the codex_cli_rs identity elsewhere; plus the
    workspace the token names (a residency-enforced workspace answers 401 without its region)."""
    endpoint = Endpoint.parse(base)
    if endpoint.scheme == "https" and endpoint.host == "chatgpt.com" and endpoint.port == 443 and (
            endpoint.path == "/backend-api/codex" or endpoint.path.startswith("/backend-api/codex/")):
        headers = {"User-Agent": f"HermesAgent/{_version()}", "originator": "hermes-agent"}
    else:
        headers = {"User-Agent": "codex_cli_rs/0.0.0 (Hermes Agent)", "originator": "codex_cli_rs"}
    claims = _claims(token).get("https://api.openai.com/auth")
    if isinstance(claims, Mapping):
        if isinstance(account := claims.get("chatgpt_account_id"), str) and account:
            headers["ChatGPT-Account-ID"] = account
        residency = claims.get("chatgpt_data_residency") or claims.get("chatgpt_compute_residency")
        if isinstance(residency, str) and residency.strip():
            headers["x-openai-internal-codex-residency"] = residency.strip()
    return headers


def _claims(token: str) -> Mapping[str, Any]:
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    try:
        found = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, binascii.Error):
        return {}
    return found if isinstance(found, Mapping) else {}


def _version() -> str:
    from importlib import metadata

    try:
        return metadata.version("hermes-agent").split("+", 1)[0]
    except metadata.PackageNotFoundError:
        return "0.0.0"


def _summary(text: str) -> str:
    """`error.message` when the body has one (Codex bodies lead with metadata), else the body; 500 chars."""
    try:
        found = json.loads(text)
    except ValueError:
        return text[:500]
    error = found.get("error") if isinstance(found, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message.strip()[:500] if isinstance(message, str) and message.strip() else text[:500]


def _input_image(ctx: ToolContext, ref: str) -> str:
    """A source as the canonical `data:` URL images/edits takes: fetched, decoded or read, then checked."""
    if not ref:
        raise BadInput("Blank image input")
    lowered = ref.lower()
    if lowered.startswith(("http://", "https://")):
        try:
            reply = Http(ctx.environ, policy=UrlPolicy.from_settings(ctx.config, ctx.environ), cancel=ctx.cancel,
                         timeout=60.0).get(ref, max_bytes=_MAX_BYTES + 1)
        except Blocked as error:
            raise BadInput(f"Image URL failed the SSRF safety check: {ref}") from error
        except HttpError as error:
            raise BadInput(error.described()) from error
        return _encode(reply.body, f"Image URL exceeds 25MB cap: {ref}",
                       f"Image URL did not return a supported image: {ref}")
    if lowered.startswith("data:"):
        if "," not in ref:
            raise BadInput("Image data URL is missing a comma separator")
        header, data = ref.split(",", 1)
        if not header.lower().startswith("data:image/") or ";base64" not in header.lower():
            raise BadInput("Only base64 data:image URLs are supported as Codex image inputs")
        return _encode(base64.b64decode(data, validate=True), "Image data URL exceeds 25MB cap",
                       "Image data URL does not contain supported image bytes")
    resolved = resolve_path(ref, ctx)
    if (refusal := read_block_error(ref, resolved, ctx)) is not None:
        raise BadInput(refusal)
    if not resolved.is_file():
        raise BadInput(f"Image input path does not exist or is not a file: {ref}")
    if resolved.stat().st_size <= 0:
        raise BadInput(f"Image input path is empty: {ref}")
    return _encode(resolved.read_bytes(), f"Image input path exceeds 25MB cap: {ref}",
                   f"Image input path is not a supported image: {ref}")


def _encode(raw: bytes, too_big: str, unsupported: str) -> str:
    if len(raw) > _MAX_BYTES:
        raise BadInput(too_big)
    mime = source.sniff(raw)
    if mime not in _RASTER:
        raise BadInput(unsupported)
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _png_size(raw: bytes) -> str | None:
    if len(raw) < 24 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", raw[16:24])
    return f"{width}x{height}"
