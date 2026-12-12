"""video_generate: one tool over the configured video backend (`specs.video_capabilities.active`).

No video API reads this machine's disk, so a local `image_url` or reference image becomes a `data:` URL
first, through the vision tools' source rules (the file tools' read refusals, sandbox confinement, the type
from the bytes). The model never picks the backend or the model: `video_gen.provider` and `video_gen.model`
do, and a `model` argument is ignored. Edit and extend are separate, provider-specific tools.
"""

import base64
from collections.abc import Mapping

from hermes.core.json import JsonObject
from hermes.tools.media.video import fal, jobs, shapes, xai
from hermes.tools.media.vision import source
from hermes.tools.net import DIRECT, Endpoints
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import video_capabilities as caps

_EDIT_REFUSAL = ("video_generate only supports text-to-video, image-to-video, and reference-to-video; use a "
                 "provider-specific tool for video edit/extend")


def video_generate(args: Mapping[str, object], ctx: ToolContext) -> str:
    return video_generate_with(args, ctx, DIRECT)


def video_generate_with(args: Mapping[str, object], ctx: ToolContext, endpoints: Endpoints) -> str:
    """*endpoints* moves the backend's origin (a test's stand-in)."""
    config = ctx.config.data if isinstance(ctx.config.data, Mapping) else {}
    prompt = _text(args.get("prompt")) or ""
    image_url = _text(args.get("image_url"))
    references = _references(args.get("reference_image_urls"))
    backend = caps.active(config, ctx.environ, ctx.home.path)
    try:
        image_url = _inline(image_url, ctx) if image_url else None
        references = tuple(_inline(ref, ctx) for ref in references)
    except source.SourceError as error:
        return shapes.refusal(f"Could not read source image: {error}")
    duration = None if args.get("duration") in (None, "") else shapes.as_int(args.get("duration"))
    aspect = _text(args.get("aspect_ratio")) or caps.DEFAULT_ASPECT_RATIO
    resolution = _text(args.get("resolution")) or caps.DEFAULT_RESOLUTION
    if not prompt:
        return shapes.refusal("prompt is required for video generation")
    if "operation" in args or "video_url" in args:
        return shapes.refusal(_EDIT_REFUSAL)
    selection = caps.Selection.read(config)
    if backend is None:
        return shapes.dumps(_no_backend(selection.provider))
    model = selection.model or backend.default_model
    if backend.name == "fal":
        model = backend.default_model  # resolved family id, including aliases
    request = shapes.Generation(prompt, model, image_url, references, duration, aspect, resolution,
                                _text(args.get("negative_prompt")), shapes.as_int(args.get("seed")),
                                _toggle(args.get("audio")), _toggle(args.get("upscale")))
    if backend.name == "fal":
        return shapes.dumps(fal.generate(ctx, request, endpoints))
    if backend.name in ("deepinfra", "openrouter"):
        return shapes.dumps(jobs.generate(ctx, request, backend.name, endpoints))
    return shapes.dumps(xai.run(ctx, "generation", prompt, lambda: xai.generation_job(request), endpoints,
                                model=model, aspect_ratio=aspect))


def _toggle(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        match value.strip().lower():
            case "true" | "yes" | "1" | "on":
                return True
            case "false" | "no" | "0" | "off":
                return False
    return None


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _references(value: object) -> tuple[str, ...]:
    items = [value] if isinstance(value, str) else value if isinstance(value, list | tuple) else []
    return tuple(item.strip() for item in items if isinstance(item, str) and item.strip())


def _inline(ref: str, ctx: ToolContext) -> str:
    if ref.lower().startswith(("http://", "https://", "data:")):
        return ref
    media = source.resolve(ref, ctx)
    return f"data:{media.mime};base64,{base64.b64encode(media.data).decode('ascii')}"


def _no_backend(configured: str | None) -> JsonObject:
    if configured:
        return shapes.failure(f"video_gen.provider='{configured}' is set but no plugin registered that name. Run "
                              "`hermes plugins list` to see installed video gen backends, or `hermes tools` → Video "
                              "Generation to pick one.", "provider_not_registered", configured)
    return shapes.failure("No video generation backend is configured. Run `hermes tools` → Video Generation to "
                          "enable one (xAI, FAL, OpenRouter, or DeepInfra).", "no_provider_configured", "")
