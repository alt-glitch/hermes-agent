"""The image providers other than FAL, each over its own HTTP API: OpenAI (and the OpenAI-shaped
DeepInfra and Meta endpoints) through `/images/generations` and `/images/edits`, xAI Grok Imagine.

Each returns `main`'s uniform result: `{success, image, model, prompt, aspect_ratio, modality,
provider, ...}` or `{success: false, image: null, error, error_type, model, prompt, aspect_ratio,
provider}`. A base64 image is saved under `cache/generated/images/`; a URL is cached there when it
can be fetched, else returned bare.
"""
from __future__ import annotations

import base64
import datetime
import logging
import mimetypes
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from hermes.core.scalars import parse_bool
from hermes.tools.net import DIRECT, Endpoints, Http, HttpError, Part, UrlPolicy, multipart
from hermes.tools.registry.types import ToolContext
from hermes.tools.media.vision import source

logger = logging.getLogger(__name__)

SIZES = {"landscape": "1536x1024", "square": "1024x1024", "portrait": "1024x1536"}
_XAI_RATIOS = {"landscape": "16:9", "square": "1:1", "portrait": "9:16"}
_GPT2 = {"gpt-image-2-low": "low", "gpt-image-2-medium": "medium", "gpt-image-2-high": "high"}
_FLARE = {f"{m}{'' if q == 'auto' else '-' + q}": (m, q) for m in ("gpt-image-2.5-flare", "gpt-image-2.5-sunburst")
          for q in ("auto", "low", "medium", "high", "xhigh", "max")}
_XAI_MODELS = ("grok-imagine-image", "grok-imagine-image-2.0", "grok-imagine-image-quality")


@dataclass(frozen=True, slots=True)
class Request:
    prompt: str
    aspect: str
    sources: tuple[str, ...]
    model: str | None            # `image_gen.model`
    controls: Mapping[str, Any] = field(default_factory=dict)   # creative controls the model sent
    upscale: bool | None = None


def success(image: str, model: str, r: Request, provider: str, modality: str = "text",
            extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    out = {"success": True, "image": image, "model": model, "prompt": r.prompt, "aspect_ratio": r.aspect,
           "modality": modality, "provider": provider}
    for key, value in (extra or {}).items():
        out.setdefault(key, value)
    return out


def failure(error: str, error_type: str, provider: str, r: Request, model: str = "", prompt: str | None = None
            ) -> dict[str, Any]:
    return {"success": False, "image": None, "error": error, "error_type": error_type, "model": model,
            "prompt": r.prompt if prompt is None else prompt, "aspect_ratio": r.aspect, "provider": provider}


def save(ctx: ToolContext, data: bytes, prefix: str, extension: str = "png") -> Path:
    folder = ctx.home.path / "cache" / "generated" / "images"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = folder / f"{prefix}_{stamp}_{uuid.uuid4().hex[:8]}.{extension}"
    path.write_bytes(data)
    return path.resolve()


def materialize(ctx: ToolContext, item: Mapping[str, Any], prefix: str, extension: str = "png") -> str | None:
    if b64 := item.get("b64_json"):
        return str(save(ctx, base64.b64decode(b64), prefix, extension))
    if url := item.get("url"):
        try:
            return str(cache_url(ctx, str(url), prefix))
        except Exception as error:
            logger.warning("image URL %s could not be cached (%s); falling back to bare URL.", url, error)
            return str(url)
    return None


_URL_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp", "image/gif": "gif"}


def cache_url(ctx: ToolContext, url: str, prefix: str) -> Path:
    """A provider's (often short-lived) image URL saved under the cache. The extension is the
    response's type, else the URL's suffix (CDNs answering `application/octet-stream`), else png."""
    reply = Http(ctx.environ, policy=UrlPolicy.from_settings(ctx.config, ctx.environ), cancel=ctx.cancel,
                 timeout=60.0).get(url, max_bytes=25 * 1024 * 1024)
    if not reply.body:
        raise ValueError(f"Image at {url} returned 0 bytes; refusing to cache.")
    path = reply.url.split("?", 1)[0].lower()
    suffix = next((e for e in ("png", "jpg", "jpeg", "webp", "gif") if path.endswith(f".{e}")), "png")
    return save(ctx, reply.body, prefix, _URL_TYPES.get(reply.content_type) or suffix.replace("jpeg", "jpg"))


def _error_text(error: HttpError) -> str:
    detail = error.json()
    if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
        return str(detail["error"].get("message") or error.text()[:300])
    return error.text()[:300]


def _source_part(ref: str, ctx: ToolContext) -> Part:
    media = source.resolve(ref, ctx)
    ext = (mimetypes.guess_extension(media.mime) or ".png").lstrip(".")
    name = ref.split("?", 1)[0].rsplit("/", 1)[-1] if ref.startswith(("http://", "https://")) else ""
    return Part("image[]", name or f"image.{ext}", media.data, media.mime)


def openai_compatible(ctx: ToolContext, r: Request, *, provider: str, base: str, key: str, model: str,
                      quality: str | None, prefix: str, label: str = "", extension: str = "png") -> dict[str, Any]:
    """`POST {base}/images/generations` (JSON) or `/images/edits` (multipart with the sources)."""
    http = Http(ctx.environ, cancel=ctx.cancel, timeout=600.0)
    # The project header is blanked for OpenAI itself: a chat project id 403s on model allow-lists.
    headers = {"Authorization": f"Bearer {key}", **({"OpenAI-Project": ""} if provider == "openai" else {})}
    fields = {"model": model, "prompt": r.prompt, "size": SIZES.get(r.aspect, SIZES["square"]), "n": 1}
    if quality is not None:
        fields["quality"] = quality
    try:
        if r.sources:
            try:
                parts = [_source_part(ref, ctx) for ref in r.sources[:16]]
            except Exception as error:
                return failure(f"Could not load source image for editing: {error}", "io_error", provider, r, model)
            body, kind = multipart({k: str(v) for k, v in fields.items()}, parts)
            reply = http.post(f"{base}/images/edits", body=body, headers={**headers, "Content-Type": kind}).json()
        else:
            reply = http.post(f"{base}/images/generations", json_body=fields, headers=headers).json()
    except HttpError as error:
        verb = "editing" if r.sources else "generation"
        label = {"openai": "OpenAI", "deepinfra": "DeepInfra", "meta-ai": "Meta"}.get(provider, provider)
        return failure(f"{label} image {verb} failed: Error code: {error.status} - {_error_text(error)}",
                       "api_error", provider, r, model)
    data = reply.get("data") or []
    if not data:
        return failure(f"{provider} returned no image data", "empty_response", provider, r, model)
    image = materialize(ctx, data[0], prefix, extension)
    if image is None:
        return failure(f"{provider} response contained neither b64_json nor URL", "empty_response", provider, r, model)
    extra: dict[str, Any] = {"size": fields["size"]}
    if data[0].get("revised_prompt"):
        extra["revised_prompt"] = data[0]["revised_prompt"]
    if quality is not None and provider == "openai":
        extra["quality"] = quality
    return success(image, label or model, r, provider, "image" if r.sources else "text", extra)


def _scoped(ctx: ToolContext, provider: str) -> Mapping[str, Any]:
    section = ctx.config.get("image_gen")
    scoped = section.get(provider) if isinstance(section, Mapping) else None
    return scoped if isinstance(scoped, Mapping) else {}


def openai(ctx: ToolContext, r: Request, endpoints: Endpoints = DIRECT) -> dict[str, Any]:
    cfg = _scoped(ctx, "openai")
    key_env = str(cfg.get("key_env") or "").strip()
    key = (ctx.environ.get(key_env, "") if key_env else "") or ctx.environ.get("OPENAI_API_KEY", "")
    if not key.strip():
        return failure("OPENAI_API_KEY not set (or the variable named by image_gen.openai.key_env is empty). Run "
                       "`hermes tools` → Image Generation → OpenAI to configure, or `hermes setup` to add the key.",
                       "auth_required", "openai", r, prompt="")
    base = (str(cfg.get("base_url") or "").strip().rstrip("/") or ctx.environ.get("OPENAI_BASE_URL", "").strip()
            or "https://api.openai.com/v1")
    tier = next((m for m in (ctx.environ.get("OPENAI_IMAGE_MODEL"), cfg.get("model"), r.model)
                 if isinstance(m, str) and (m in _GPT2 or m in _FLARE)), "gpt-image-2-medium")
    api_model, quality = ("gpt-image-2", _GPT2[tier]) if tier in _GPT2 else _FLARE[tier]
    return openai_compatible(ctx, r, provider="openai", base=base, key=key.strip(), model=api_model,
                             quality=quality, prefix=f"openai_{tier}", label=tier)


def deepinfra(ctx: ToolContext, r: Request, endpoints: Endpoints = DIRECT) -> dict[str, Any]:
    if r.sources:
        return failure("DeepInfra image generation is text-to-image only in this backend; image_url and "
                       "reference_image_urls are unsupported.", "modality_unsupported", "deepinfra", r)
    key = ctx.environ.get("DEEPINFRA_API_KEY", "").strip()
    if not key:
        return failure("DEEPINFRA_API_KEY not set. Run `hermes tools` → Image Generation → DeepInfra to configure, "
                       "or `hermes setup` to add the key.", "auth_required", "deepinfra", r)
    cfg = _scoped(ctx, "deepinfra")
    base = (str(cfg.get("base_url") or "") or ctx.environ.get("DEEPINFRA_BASE_URL", "")
            or "https://api.deepinfra.com/v1/openai").strip().rstrip("/")
    live = _deepinfra_catalog(ctx, ctx.environ.get("DEEPINFRA_BASE_URL", "").strip().rstrip("/")
                              or "https://api.deepinfra.com/v1/openai", key)
    model = (ctx.environ.get("DEEPINFRA_IMAGE_MODEL", "").strip() or str(cfg.get("model") or "").strip()
             or (live[0] if live else ""))
    if not model:
        return failure("No DeepInfra image-gen model available. Pin one in config.yaml under "
                       "image_gen.deepinfra.model, set DEEPINFRA_IMAGE_MODEL, or check connectivity to "
                       "api.deepinfra.com so the live catalog can be fetched.", "no_model_available", "deepinfra", r)
    return openai_compatible(ctx, r, provider="deepinfra", base=base, key=key, model=model, quality=None,
                             prefix=f"deepinfra_{model.split('/', 1)[-1].replace(':', '_')}")


def _deepinfra_catalog(ctx: ToolContext, base: str, key: str) -> list[str]:
    """The `image-gen`-tagged model ids of DeepInfra's live catalog (`[]` when unreachable)."""
    try:
        data = Http(ctx.environ, cancel=ctx.cancel, timeout=5.0).get(
            f"{base}/models?filter=true&sort_by=hermes", headers={"Authorization": f"Bearer {key}"}).json().get("data")
    except Exception:
        return []
    return [str(item["id"]) for item in data if isinstance(item, dict) and item.get("id")
            and isinstance(item.get("metadata"), dict) and "image-gen" in (item["metadata"].get("tags") or [])
            ] if isinstance(data, list) else []


def meta(ctx: ToolContext, r: Request, endpoints: Endpoints = DIRECT) -> dict[str, Any]:
    key = next((v for v in (ctx.environ.get(k, "").strip() for k in ("MODEL_API_KEY", "META_API_KEY",
                                                                     "META_MODEL_API_KEY")) if v), "")
    if not key:
        return failure("META_MODEL_API_KEY not set. Run `hermes tools` -> Image Generation -> Meta to configure.",
                       "auth_required", "meta-ai", r)
    base = ctx.environ.get("META_BASE_URL", "").strip() or "https://api.meta.ai/v1"
    model = next((m for m in (r.model, ctx.environ.get("META_IMAGE_MODEL"), _scoped(ctx, "meta-ai").get("model"))
                  if m == "muse-image-1.0"), "muse-image-1.0")
    return openai_compatible(ctx, r, provider="meta-ai", base=base, key=key, model=model, quality=None,
                             prefix="meta", extension="webp")


def xai(ctx: ToolContext, r: Request, endpoints: Endpoints = DIRECT) -> dict[str, Any]:
    from hermes.tools.web.settings import WebSettings
    from hermes.tools.web.xai import credentials

    key, base = credentials(WebSettings.read(ctx))
    if not key:
        return failure("No xAI credentials found. Configure xAI OAuth in `hermes model` or set XAI_API_KEY.",
                       "missing_api_key", "xai", r)
    cfg = _scoped(ctx, "xai")
    resolution = cfg.get("resolution") if cfg.get("resolution") in ("1k", "2k") else "1k"
    live = _xai_live(ctx, endpoints.url(base).rstrip("/"), key)
    catalog: dict[str, list[str]] = {**{m: [] for m in _XAI_MODELS}, **live}
    model = next((m for m in (r.model, ctx.environ.get("XAI_IMAGE_MODEL"), cfg.get("model")) if m in catalog),
                 "grok-imagine-image")
    if len(r.sources) > 3:
        return failure("xAI image editing supports at most 3 source images", "too_many_references", "xai", r,
                       "grok-imagine-image-quality")
    if r.sources:
        explicit = r.model or ctx.environ.get("XAI_IMAGE_MODEL") or cfg.get("model")
        model = explicit if explicit in catalog and "image" in catalog[explicit] else "grok-imagine-image-quality"
        fields = [{"url": s, "type": "image_url"} if s.lower().startswith(("http://", "https://", "data:"))
                  else {"url": _inline(s, ctx), "type": "image_url"} for s in r.sources]
        body: dict[str, Any] = {"model": model, "prompt": r.prompt,
                                **({"image": fields[0]} if len(fields) == 1 else {"images": fields})}
        url = endpoints.url(f"{base}/images/edits")
    else:
        body = {"model": model, "prompt": r.prompt, "aspect_ratio": _XAI_RATIOS.get(r.aspect, "1:1"),
                "resolution": resolution}
        url = endpoints.url(f"{base}/images/generations")
    options, notice = _storage(ctx)
    if options is not None:
        body["storage_options"] = options
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "Hermes-Agent/0.0.0"}
    try:
        reply = Http(ctx.environ, cancel=ctx.cancel, timeout=120.0).post(url, json_body=body, headers=headers).json()
    except HttpError as error:
        return failure(f"xAI image generation failed ({error.status}): {_error_text(error)}", "api_error", "xai", r,
                       model)
    data = reply.get("data") or []
    if not data:
        return failure("xAI returned no image data", "empty_response", "xai", r, model)
    first: dict[str, Any] = data[0] if isinstance(data[0], dict) else {}
    found = first.get("file_output")
    output: dict[str, Any] = found if isinstance(found, dict) else {}
    public = output.get("public_url") if isinstance(output.get("public_url"), str) else None
    image = public or materialize(ctx, first, f"xai_{model}")
    if image is None:
        return failure("xAI response contained neither b64_json nor URL", "empty_response", "xai", r, model)
    extra: dict[str, Any] = {"storage_enabled": options is not None}
    if not r.sources:
        extra["resolution"] = resolution
    if notice:
        extra["storage_notice"] = notice
    if public:
        extra["public_url"] = public
    extra.update({k: output[k] for k in _FILE_KEYS if k in output})
    if reply.get("usage"):
        extra["usage"] = reply["usage"]
    return success(image, model, r, "xai", "image" if r.sources else "text", extra)


_STORAGE_MAX_S, _STORAGE_SAFE_S = 30 * 24 * 3600, 2 * 24 * 3600
_FILE_KEYS = ("filename", "expires_at", "public_url_expires_at", "public_url_error", "storage_error")


def _expiry(value: Any) -> int | None:
    """An xAI storage TTL in seconds, or None for permanent storage (omitted on the wire)."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip().lower()
        if value in ("", "default", "none", "null", "never", "permanent", "forever", "0"):
            return None
        try:
            value = int(value)
        except ValueError:
            return _STORAGE_SAFE_S
    if not isinstance(value, int | float) or isinstance(value, bool):
        return _STORAGE_SAFE_S
    return None if int(value) <= 0 else min(int(value), _STORAGE_MAX_S)


def _storage(ctx: ToolContext) -> tuple[dict[str, Any] | None, str | None]:
    """xAI Imagine storage (on unless `image_gen.xai.storage.enabled: false`): the request's
    `storage_options`, and the notice shown once per profile the first time it applies."""
    raw = _scoped(ctx, "xai").get("storage")
    raw = raw if isinstance(raw, Mapping) else {}
    if not parse_bool(raw.get("enabled"), True):
        return None, None
    expires = _expiry(raw.get("expires_after"))
    stamp = datetime.datetime.now(datetime.UTC).strftime("%Y%m%d-%H%M%S")
    options: dict[str, Any] = {"filename": f"hermes-xai-image-{stamp}-{uuid.uuid4().hex[:8]}.png",
                               "public_url": parse_bool(raw.get("public_url"), True)}
    if expires is not None:
        options["expires_after"] = expires
    days = None if expires is None else expires / 86400
    retention = "without an automatic expiry" if days is None else f"for about {days:g} day{'s' if days != 1 else ''}"
    notice = (f"xAI Imagine storage is enabled so generated media gets a reusable public URL {retention}. xAI may "
              "bill for stored files and public URL hosting. Disable this with `image_gen.xai.storage.enabled: false` "
              "or set `expires_after` to change the retention.")
    marker = ctx.home.path / "state" / "image_gen_xai_storage_notice_seen"
    try:
        if marker.exists():
            return options, None
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(datetime.datetime.now(datetime.UTC).isoformat() + "\n", encoding="utf-8")
    except OSError:
        pass
    return options, notice


def _xai_live(ctx: ToolContext, base: str, key: str) -> dict[str, list[str]]:
    """The live model catalog (id -> input modalities); `{}` when unreachable."""
    try:
        data = Http(ctx.environ, cancel=ctx.cancel, timeout=10.0).get(
            f"{base}/image-generation-models",
            headers={"Authorization": f"Bearer {key}", "User-Agent": "Hermes-Agent/0.0.0"}).json()
    except Exception:
        return {}
    rows = data.get("models") or data.get("data") or [] if isinstance(data, dict) else []
    return {str(e.get("id") or e.get("name")).strip(): list(e.get("input_modalities") or [])
            for e in rows if isinstance(e, dict) and str(e.get("id") or e.get("name") or "").strip()}


def _inline(ref: str, ctx: ToolContext) -> str:
    media = source.resolve(ref, ctx)
    return f"data:{media.mime};base64,{base64.b64encode(media.data).decode('ascii')}"


PROVIDERS = {"openai": openai, "deepinfra": deepinfra, "meta-ai": meta, "xai": xai}
