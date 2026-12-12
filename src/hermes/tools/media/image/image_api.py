"""OpenRouter's separate Image API. A positive model match opts into its request format.

The chat chain is known in advance. Other, unrecognized names are checked against the
profile's catalog once per 15 minutes per credential. No request runs during prompt building.
"""

import base64
import hashlib
import http.client
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from hermes.core.json import JsonObject, as_array, as_object, as_str, parse_object
from hermes.core.scalars import parse_float, parse_int
from hermes.tools.media.image.providers import Request, cache_url, failure, save, success
from hermes.tools.net import Http, HttpError, TooLarge
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import image_capabilities

_RETRYABLE = {402, 404, 408, 409, 425, 429, 500, 502, 503, 504}
_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp", "image/gif": "gif",
        "image/svg+xml": "svg"}
_REPORTED = ("resolution", "quality", "background", "output_format", "seed", "n")


@dataclass(frozen=True, slots=True)
class Options:
    aspect_ratios: tuple[str, ...] = ()
    resolutions: tuple[str, ...] = ()
    quality: tuple[str, ...] = ()
    background: tuple[str, ...] = ()
    output_format: tuple[str, ...] = ()
    compression: bool = False
    seed: bool = False
    max_n: int = 1
    max_refs: int = 16


@dataclass(frozen=True, slots=True)
class Catalog:
    ratios: tuple[str, ...]
    preferences: Mapping[str, tuple[str, ...]]
    models: Mapping[str, Options]


@cache
def catalog() -> Catalog:
    data = json.loads(Path(__file__).with_name("openrouter.json").read_text(encoding="utf-8"))
    schemas = image_capabilities.catalog()["providers"]["openrouter"]["models"]
    models = {}
    for name, item in data["models"].items():
        models[name] = Options(tuple(item["aspect_ratios"]), tuple(item["resolutions"]), tuple(item["quality"]),
                               tuple(item["background"]), tuple(item["output_format"]), item["compression"],
                               item["seed"], item["max_n"], schemas[name]["max_reference_images"])
    return Catalog(tuple(data["ratios"]), {k: tuple(v) for k, v in data["preferences"].items()}, models)


def _setting(ctx: ToolContext, name: str) -> object:
    return (ctx.environ.get(f"OPENROUTER_IMAGE_API_{name.upper()}", "").strip()
            or ctx.config.get(("image_gen", "openrouter", name)))


def selected(ctx: ToolContext, model: str, base: str, key: str, chat_models: tuple[str, ...]) -> bool:
    forced = str(_setting(ctx, "surface") or "").strip().lower()
    if forced in ("images", "chat"):
        return forced == "images"
    if model in chat_models:
        return False
    if model in catalog().models:
        return True
    cache_key = "image.catalog." + hashlib.sha256(f"{base}\0{key}".encode()).hexdigest()
    now = time.monotonic()
    cached = ctx.state.extra.get(cache_key)
    if cached and 0 <= now - cached[0] < 900:
        return model in cached[1]
    ctx.cancel.check()
    try:
        reply = Http(ctx.environ, cancel=ctx.cancel).get(f"{base}/images/models", redirects=0,
                                                       headers={"Authorization": f"Bearer {key}"})
        rows = as_array(parse_object(reply.body).get("data")) or []
        ids = frozenset(row.get("id") for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str))
    except (ValueError, OSError, HttpError, TooLarge, http.client.HTTPException):
        ctx.cancel.check()
        ids = frozenset()
    ctx.state.extra[cache_key] = (now, ids)
    return model in ids


def _ratio(semantic: str, options: Options, forced: str, notes: list[str]) -> str | None:
    supported = options.aspect_ratios
    if forced:
        if forced in (supported or catalog().ratios):
            return forced
        notes.append(f"requested aspect_ratio '{forced}' is unsupported by this model; "
                     f"used the '{semantic}' mapping instead")
    if not supported:
        notes.append("model is not in this backend's catalog, so its aspect_ratio enum is "
                     f"unknown; the field was omitted and '{semantic}' was not applied")
        return None
    fallback = "auto" if "auto" in supported else supported[0]
    return next((v for v in catalog().preferences.get(semantic, ()) if v in supported), fallback)


def payload(ctx: ToolContext, model: str, request: Request, references: list[str]) -> tuple[JsonObject, list[str]]:
    params: JsonObject = {"model": model, "prompt": request.prompt}
    options = catalog().models.get(model, Options())
    notes: list[str] = []
    forced = (as_str(_setting(ctx, "aspect_ratio")) or "").strip()
    if ratio := _ratio(request.aspect, options, forced, notes):
        params["aspect_ratio"] = ratio
    for name, allowed in (("resolution", options.resolutions), ("quality", options.quality),
                          ("background", options.background), ("output_format", options.output_format)):
        value = (as_str(_setting(ctx, name)) or "").strip()
        if not value:
            continue
        if not allowed:
            notes.append(f"'{name}' is not supported by this model; dropped")
        elif value not in allowed:
            notes.append(f"'{name}={value}' is not valid for this model (accepts {', '.join(allowed)}); dropped")
        else:
            params[name] = value
    for name, supported in (("output_compression", options.compression), ("seed", options.seed)):
        raw = _setting(ctx, name)
        if isinstance(raw, bool) or not isinstance(raw, (str, float, int)):
            continue
        try:
            number = int(raw)
        except (ValueError, OverflowError):
            continue
        if supported:
            params[name] = max(0, min(100, number)) if name == "output_compression" else number
        else:
            notes.append(f"'{name}' is not supported by this model; dropped")
    count = parse_int(_setting(ctx, "n"), 1)
    if count > 1:
        if count > options.max_n:
            notes.append(f"'n={count}' exceeds this model's cap of {options.max_n}; clamped")
        params["n"] = min(count, options.max_n)
    if len(references) > options.max_refs:
        notes.append(f"{len(references)} reference image(s) supplied but this model accepts "
                     f"{options.max_refs}; extras dropped")
    if usable := references[:options.max_refs]:
        params["input_references"] = [{"type": "image_url", "image_url": {"url": url}} for url in usable]
    return params, notes


def error_text(error: HttpError) -> str:
    body = error.json()
    detail = (as_object(body) or {}).get("error")
    if isinstance(detail, str):
        return detail.strip()
    if not isinstance(detail, dict):
        return (json.dumps(body) if body else error.text())[:300] or f"HTTP {error.status}"
    text = as_str(detail.get("message")) or ""
    if detail.get("name") == "ZodError" and text:
        try:
            issues = as_array(json.loads(text)) or []
        except ValueError:
            issues = []
        lines = []
        for issue in issues:
            if isinstance(issue, dict):
                location = ".".join(str(v) for v in as_array(issue.get("path")) or []) or "request"
                lines.append(f"{location}: {issue.get('message') or 'invalid'}")
        if lines:
            return "; ".join(lines)[:400]
    return (text.strip() or json.dumps(detail))[:300]


def _save(ctx: ToolContext, data: list[JsonObject], model: str) -> list[str]:
    slug = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in model)
    prefix = f"openrouter_{slug}"
    saved: list[str] = []
    for entry in data:
        if encoded := as_str(entry.get("b64_json")):
            mime = (as_str(entry.get("media_type")) or "").split(";")[0].strip().lower()
            raw = base64.b64decode(encoded)
            if raw:
                saved.append(str(save(ctx, raw, prefix, _EXT.get(mime, "png"))))
        elif url := as_str(entry.get("url")):
            saved.append(str(cache_url(ctx, url.strip(), prefix)))
    return saved


def generate(ctx: ToolContext, r: Request, model: str, base: str, key: str, headers: Mapping[str, str],
             references: list[str], unreadable: list[str]) -> tuple[dict[str, Any], str | None]:
    def fail(reason: str, kind: str, *, retry: bool = False) -> tuple[dict[str, Any], str | None]:
        text = reason.replace(key, "[redacted]")
        return failure(text, kind, "openrouter", r, model), "failed on the image API" if retry else None

    if unreadable and not references:
        return fail("Could not read the reference image(s) requested for editing: " + ", ".join(unreadable)
                    + ". Refusing to silently fall back to text-to-image.", "io_error")
    params, notes = payload(ctx, model, r, references)
    if unreadable:
        notes.insert(0, f"dropped unreadable reference image(s): {', '.join(unreadable)}")
    timeout = max(1.0, parse_float(_setting(ctx, "timeout"), 300))
    ctx.cancel.check()
    try:
        reply = Http(ctx.environ, cancel=ctx.cancel, timeout=timeout).post(
            f"{base}/images/generations", headers={**headers, "Authorization": f"Bearer {key}"},
            json_body=params, redirects=0)
        body = parse_object(reply.body)
    except HttpError as error:
        message = error_text(error)
        if error.status in (401, 403):
            return fail(f"OpenRouter rejected the API key ({error.status}): {message}", "auth_error")
        if error.status == 404:
            return fail(f"Model '{model}' does not exist on the OpenRouter Image API "
                        f"(its catalog is separate from chat-completions — check GET {base}/images/models).",
                        "model_access", retry=True)
        return fail(f"OpenRouter image generation failed ({error.status}): {message}", "api_error",
                    retry=error.status in _RETRYABLE)
    except TimeoutError:
        ctx.cancel.check()
        return fail(f"OpenRouter image generation timed out ({timeout:g}s)", "timeout", retry=True)
    except (OSError, ValueError, TooLarge, http.client.HTTPException) as error:
        ctx.cancel.check()
        return fail(f"OpenRouter image generation failed: {error}", "api_error")
    data = [v for v in as_array(body.get("data")) or [] if isinstance(v, dict)]
    if not data:
        return fail(f"OpenRouter returned no image data for '{model}'.", "empty_response", retry=True)
    try:
        saved = _save(ctx, data, model)
    except (OSError, ValueError, HttpError, TooLarge, http.client.HTTPException) as error:
        ctx.cancel.check()
        return fail(f"Could not save generated image: {error}", "io_error")
    if not saved:
        return fail("OpenRouter response carried neither b64_json nor url.", "empty_response")
    extra: JsonObject = {"endpoint": "images/generations", "exact_aspect_ratio": params.get("aspect_ratio")}
    extra.update({name: params[name] for name in _REPORTED if name in params})
    if len(saved) > 1:
        extra["additional_images"] = [path for path in saved[1:]]
    if references:
        extra["reference_images_used"] = len(as_array(params.get("input_references")) or [])
    if notes:
        extra["notes"] = [note for note in notes]
    usage = as_object(body.get("usage")) or {}
    if isinstance(cost := usage.get("cost"), (int, float)):
        extra["cost_usd"] = cost
    if isinstance(tokens := usage.get("total_tokens"), int):
        extra["total_tokens"] = tokens
    return success(saved[0], model, r, "openrouter", "image" if references else "text", extra), None
