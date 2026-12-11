"""image_generate: one image from the configured backend, by `image_gen.provider` then FAL.

- A named provider (`openai`, `openai-codex`, `xai`, `deepinfra`, `meta-ai`, `krea`) answers with its
  own result shape; an exception it raises is reported as `provider_exception`.
- Under the managed selection (`nous`, or never configured) a Krea model id goes to the Nous
  gateway's Krea route when it is reachable; a Krea refusal that provably created no job reruns on
  FAL's default model (`image_gen.krea.fallback_to_fal: false` turns that off).
- Otherwise FAL: direct with `FAL_KEY` or through the Nous gateway, by the stored selection (`nous`
  is the gateway only; another stored provider is direct only; never configured tries both). With
  source images an edit-capable model takes its edit endpoint; a text-only model refuses them.
- Under a sandboxed terminal backend a source path is read the way vision reads it (media caches
  only) and sent inline; on this host a path is read where it is.
"""

import json
import logging
from collections.abc import Mapping
from typing import Any

from hermes.core.scalars import parse_bool
from hermes.model import Cancelled
from hermes.tools.media.image import codex, openrouter
from hermes.tools.media.image import fal as _fal
from hermes.tools.media.image import krea as _krea
from hermes.tools.media.image.providers import PROVIDERS, Request
from hermes.tools.media.vision import source
from hermes.tools.net import DIRECT, Endpoints, Http
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import availability
from hermes.tools.specs import image_capabilities as _caps

logger = logging.getLogger(__name__)

NO_BACKEND = (
    "Image generation is unavailable in this environment.\n\nMissing requirements:\n"
    "  - FAL_KEY environment variable is not set\n"
    "  - Log in to Nous Portal to use managed FAL image generation: run `hermes model`. Billing and credits are "
    "managed at https://portal.nousresearch.com/billing.\n\n"
    "To enable image generation, do one of:\n"
    "  1. Get a free API key at https://fal.ai and set FAL_KEY=<your-key> (then restart the session)\n"
    "  3. Configure a different image_gen provider via `hermes tools` → Image Generation (run `hermes plugins list` "
    "to see installed backends)")
_CONTROLS = ("creativity", "intensity", "complexity", "movement", "thinking", "resolution")


def _provider_error(error: str, error_type: str) -> str:
    return json.dumps({"success": False, "image": None, "error": error, "error_type": error_type})


def _aspect(value: Any) -> str:
    text = value.strip().lower() if isinstance(value, str) else ""
    return text if text in ("landscape", "square", "portrait") else "landscape"


def _sources(args: Mapping[str, Any]) -> list[str]:
    refs = args.get("reference_image_urls")
    refs = [refs] if isinstance(refs, str) else refs if isinstance(refs, list | tuple) else []
    return [c.strip() for c in (args.get("image_url"), *refs) if isinstance(c, str) and c.strip()]


def _inline(ref: str, ctx: ToolContext) -> str:
    """A local path as a `data:` URL (credential and confinement rules of vision); URLs pass through."""
    if ref.lower().startswith(("http://", "https://", "data:")):
        return ref
    import base64

    media = source.resolve(ref, ctx)
    return f"data:{media.mime or 'application/octet-stream'};base64,{base64.b64encode(media.data).decode('ascii')}"


def image_generate(args: Mapping[str, Any], ctx: ToolContext) -> str:
    return generate_with(args, ctx)


def generate_with(args: Mapping[str, Any], ctx: ToolContext, endpoints: Endpoints = DIRECT,
                  clock: _krea.Clock = _krea.SYSTEM) -> str:
    prompt = args.get("prompt", "")
    if not prompt:
        return json.dumps({"error": "prompt is required for image generation"}, ensure_ascii=False)
    sources = _sources(args)
    if sources and availability.terminal_backend(ctx).lower() not in ("local", ""):
        try:
            sources = [_inline(s, ctx) for s in sources]
        except source.SourceError as error:
            return _provider_error(f"Could not read source image: {error}", "SourceError")
    section = ctx.config.get("image_gen")
    selection = _caps.Selection.read(section if isinstance(section, Mapping) else {})
    provider = selection.provider
    upscale = args.get("upscale")
    upscale = upscale if isinstance(upscale, bool) else None
    request = Request(str(prompt).strip(), _aspect(args.get("aspect_ratio")), tuple(sources), selection.model,
                      {name: args[name] for name in _CONTROLS if name in args}, upscale)
    if provider == "openrouter" or (provider == "nous" and selection.model and selection.model not in _krea.MODELS
                                    and selection.model not in _caps.catalog()["fal_models"]):
        return json.dumps(openrouter.generate(ctx, request, provider, endpoints))  # the Portal: its own ids
    if provider not in (None, "fal", "nous"):
        return _named(ctx, provider, request, endpoints, clock)
    if selection.model in _krea.MODELS and (gateway := _krea_gateway(ctx)) is not None:
        try:
            result = _krea.generate(ctx, request, gateway, endpoints, clock)
        except Cancelled:
            raise
        except Exception as error:
            return _provider_error(f"Managed Krea generation error: {error}", "provider_exception")
        return _fall_back_to_fal(ctx, result, request, args.get("aspect_ratio", "landscape"), endpoints)
    return generate_fal(ctx, selection, str(prompt), args.get("aspect_ratio", "landscape"), sources, upscale,
                        endpoints)


def _named(ctx: ToolContext, provider: str, request: Request, endpoints: Endpoints, clock: _krea.Clock) -> str:
    try:
        if provider == "krea":
            key = availability.env(ctx, "KREA_API_KEY")
            account = _krea_gateway(ctx) or (_krea.Account(_krea.BASE, key, False) if key else None)
            return json.dumps(_krea.generate(ctx, request, account, endpoints, clock))
        if provider == "openai-codex":
            return json.dumps(codex.generate(ctx, request))
        run = PROVIDERS.get(provider)
        if run is None:
            return _provider_error(f"image_gen.provider='{provider}' is set but no plugin registered that name. Run "
                                   "`hermes plugins list` to see available image gen backends.",
                                   "provider_not_registered")
        return json.dumps(run(ctx, request, endpoints))
    except Cancelled:
        raise
    except Exception as error:
        logger.warning("Image gen provider '%s' raised: %s", provider, error)
        return _provider_error(f"Provider '{provider}' error: {error}", "provider_exception")


def _krea_gateway(ctx: ToolContext) -> _krea.Account | None:
    """The Nous gateway's Krea route under the managed selection (stored `nous`, or never configured
    and no `KREA_API_KEY`); an explicit vendor selection pins direct Krea."""
    from hermes.tools.web.settings import WebSettings

    selected = _stored_selection(ctx)
    if selected not in (None, "nous") or (selected is None and availability.env(ctx, "KREA_API_KEY")):
        return None
    settings = WebSettings.read(ctx)
    token = settings.entitled_gateway_token()
    return _krea.Account(settings.gateway_url("krea").rstrip("/"), token, True) if token else None


def _fall_back_to_fal(ctx: ToolContext, result: dict[str, Any], r: Request, aspect_ratio: Any,
                      endpoints: Endpoints) -> str:
    """A managed Krea refusal that provably created no job (a job that exists is already billed and may
    still finish) reruns text-only on FAL's default model; source images never fall back, since FAL's
    edit endpoints mean something else."""
    section = ctx.config.get("image_gen")
    krea = section.get("krea") if isinstance(section, Mapping) else None
    if (result.get("success") or not result.get("fallback_eligible") or r.sources
            or (isinstance(krea, Mapping) and krea.get("fallback_to_fal") is False)):
        return json.dumps(result)
    logger.warning("Managed Krea refused the request before starting a job; falling back to FAL: %s", result["error"])
    default = _caps.catalog()["default_model"]
    fal = json.loads(generate_fal(ctx, _caps.Selection(None, default), r.prompt, aspect_ratio, [], r.upscale,
                                  endpoints))
    note = (f"Krea was unavailable, so this image was generated on FAL ({default}) instead." if fal.get("success")
            else f"Krea was unavailable and the fallback to FAL ({default}) also failed.")
    if fal.get("upscaled"):
        note += f" The upscale ran on FAL's {_caps.catalog()['upscaler']['model']}, not Krea Enhance."
    fal.update(provider="fal", model=default, fallback_from="krea", fallback_reason=result.get("error"), note=note)
    return json.dumps(fal)


def _stored_selection(ctx: ToolContext) -> str | None:
    raw = ctx.config.user.get("image_gen") if isinstance(ctx.config.user, Mapping) else None
    if not isinstance(raw, Mapping):
        return None
    if parse_bool(raw.get("use_gateway"), False):
        return "nous"
    return next((str(raw[k]).strip().lower() for k in ("provider", "backend", "cloud_provider")
                 if raw.get(k) is not None and str(raw[k]).strip()), None)


def _fal_origin(ctx: ToolContext) -> str:
    """`FAL_QUEUE_RUN_HOST`, else `queue.` + `FAL_RUN_HOST`: the hosts the FAL SDK has always honoured."""
    host = availability.env(ctx, "FAL_QUEUE_RUN_HOST") or f"queue.{availability.env(ctx, 'FAL_RUN_HOST') or 'fal.run'}"
    return f"https://{host}"


def _queue(ctx: ToolContext, endpoints: Endpoints) -> _fal.Queue:
    """Direct or managed by the stored selection; raises ValueError with the user-facing reason."""
    from hermes.tools.web.settings import WebSettings, selection_error

    settings = WebSettings.read(ctx)
    key, token = availability.env(ctx, "FAL_KEY"), settings.entitled_gateway_token()
    http = Http(ctx.environ, cancel=ctx.cancel, timeout=60.0)
    managed = _fal.Queue(settings.gateway_url("fal-queue"), token, http) if token else None
    direct = _fal.Queue(endpoints.url(_fal_origin(ctx)), key, http) if key else None
    selected = _stored_selection(ctx)
    if selected == "nous":
        if managed is None:
            raise ValueError(selection_error(
                "nous", "the Nous Tool Gateway is not available (not entitled or unreachable)", "image_gen"))
        return managed
    if selected is not None:
        if direct is None:
            raise ValueError(selection_error(selected, "FAL_KEY is not set", "image_gen"))
        return direct
    if (queue := direct or managed) is None:
        raise ValueError(NO_BACKEND)
    return queue


def generate_fal(ctx: ToolContext, selection: _caps.Selection, prompt: str, aspect_ratio: Any, sources: list[str],
                 upscale: bool | None, endpoints: Endpoints = DIRECT) -> str:
    model_id, meta = _caps.fal_model(selection, ctx.environ)
    use_edit = bool(sources) and bool(meta.get("edit_endpoint"))
    try:
        if not prompt.strip():
            raise ValueError("Prompt is required and must be a non-empty string")
        queue = _queue(ctx, endpoints)
        if sources and not meta.get("edit_endpoint"):
            raise ValueError(f"Model '{meta.get('display', model_id)}' ({model_id}) is not capable of image-to-image "
                             "/ editing. Provide a text-only prompt (omit image_url), or switch to an edit-capable "
                             "model via `hermes tools` → Image Generation.")
        aspect = aspect_ratio.lower().strip() if isinstance(aspect_ratio, str) else "landscape"
        aspect = aspect if aspect in ("landscape", "square", "portrait") else "landscape"
        if use_edit:
            limit = int(meta.get("max_reference_images") or 1)
            try:
                inline = [_inline(s, ctx) for s in (sources[:limit] if limit > 0 else sources)]
            except source.SourceError as error:
                raise ValueError(f"Could not read source image: {error}") from error
            endpoint = meta["edit_endpoint"]
            body = _fal.payload(meta, prompt, aspect, _fal.fit_inline(inline, ctx.packages))
        else:
            endpoint, body = model_id, _fal.payload(meta, prompt, aspect)
        result = queue.run(endpoint, body, ctx.cancel)
        images = [i for i in (result or {}).get("images", []) if isinstance(i, dict) and "url" in i] \
            if isinstance(result, dict) and "images" in result else None
        if images is None:
            raise ValueError("Invalid response from FAL.ai API — no images returned")
        if not images:
            raise ValueError("No valid image URLs returned from API" if result.get("images") else
                             "No images were generated")
        first = images[0]
        should_upscale = bool(upscale) if upscale is not None else bool(meta.get("upscale")) and not use_edit
        url, upscaled = first["url"], False
        if should_upscale:
            url, upscaled = _upscale(queue, first["url"], prompt.strip(), ctx)
        response = {"success": True, "image": url, "modality": "image" if use_edit else "text", "upscaled": upscaled}
    except _fal.Interrupted as error:
        response = {"success": False, "image": None, "error": str(error), "error_type": "ImageGenerationInterrupted"}
    except Exception as error:
        logger.error("Error generating image: %s", error, exc_info=True)
        response = {"success": False, "image": None, "error": str(error), "error_type": type(error).__name__}
    return json.dumps(response, indent=2, ensure_ascii=False)


def _upscale(queue: _fal.Queue, image_url: str, prompt: str, ctx: ToolContext) -> tuple[str, bool]:
    """The upscaled image, or the original when the upscaler fails (an interrupt still stops)."""
    try:
        result = queue.run(_caps.catalog()["upscaler"]["model"],
                           _fal.upscale_arguments(_caps.catalog()["upscaler"], image_url, prompt), ctx.cancel)
    except _fal.Interrupted:
        raise
    except Exception as error:
        logger.error("Error upscaling image: %s", error)
        return image_url, False
    if isinstance(result, dict) and isinstance(result.get("image"), dict) and result["image"].get("url"):
        return result["image"]["url"], True
    logger.warning("Using original image as fallback (upscale failed)")
    return image_url, False
