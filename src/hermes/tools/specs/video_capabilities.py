"""Which video backend video_generate uses, what it can do, and the schema the model is shown for it. Light:
config, environment and `auth.json` only, so a surface build can render it.

The configured provider wins. With none pinned, use the sole provider with credentials.
The network is never needed to prepare the prompt. Live limits refresh during generation.
"""

import copy
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hermes.core.json import JsonObject, JsonValue, as_object, as_str
from hermes.core.scalars import parse_bool
from hermes.tools import xai_access
from hermes.tools.media.imagine import Storage
from hermes.tools.registry.types import SurfaceContext
from hermes.tools.specs import RenderContext, availability
from hermes.tools.specs import video_models as models
from hermes.tools.specs.media import login_present, media_route

COMMON_ASPECT_RATIOS = ("16:9", "9:16", "1:1", "4:3", "3:4", "3:2", "2:3", "21:9")
COMMON_RESOLUTIONS = ("480p", "540p", "720p", "768p", "1080p")
DEFAULT_ASPECT_RATIO, DEFAULT_RESOLUTION = "16:9", "720p"
BUILT = ("xai", "fal", "openrouter", "deepinfra")

GENERIC = (
    "Generate video from text, a still image or reference images (configured model). Pass `image_url` to animate an "
    "image or `reference_image_urls` for reference-to-video. Video edit/extend workflows are not part of this "
    "unified surface; use a dedicated provider-specific tool when one is available. The backend and model family are "
    "user-configured via `hermes tools` → Video Generation; the agent does not pick them. Long-running generations "
    "may take 30 seconds to several minutes — the call blocks until the video is ready. Returns the result in the "
    "`video` field — either an HTTP URL or an absolute file path; reference it in your response using the current "
    "platform's file-delivery convention.")
NO_BACKEND = ("\nNo video backend is available. Calls will return an error until the user picks one via `hermes "
              "tools` → Video Generation.")
XAI_CHAINING = ("chaining: for edit/extend pass the public HTTPS MP4 in `video` or `public_url` from the prior Imagine "
                "result (files-cdn). For image-to-video / reference-to-video pass public image URLs the same way")
_UPSCALE = ("High-resolution pass via the backend's video upscaler (~2x, extra cost/latency). Omit for native "
            "resolution.")
# Capability flag -> the argument it advertises, in the order the schema lists them.
_FLAGGED: tuple[tuple[str, str, JsonObject], ...] = (
    ("negative_prompt", "negative_prompt", {"type": "string", "description": "Content to avoid in the output."}),
    ("audio", "audio", {"type": "boolean", "description": "Enable native audio generation (affects pricing tier)."}),
    ("seed", "seed", {"type": "integer", "description": "Seed for reproducible outputs."}),
    ("upscale", "upscale", {"type": "boolean", "description": _UPSCALE}),
)


@dataclass(frozen=True, slots=True)
class Model:
    id: str
    modalities: frozenset[str]          # "text", "image": what a call may start from


@dataclass(frozen=True, slots=True)
class Backend:
    name: str
    modalities: frozenset[str]
    aspect_ratios: tuple[str, ...]
    resolutions: tuple[str, ...]
    min_duration: int
    max_duration: int
    flags: frozenset[str]               # the `_FLAGGED` arguments it honours
    max_reference_images: int
    models: tuple[Model, ...]
    default_model: str
    notes: tuple[str, ...]              # `- <note>` lines of the description


XAI_TEXT_MODEL, XAI_IMAGE_MODEL = "grok-imagine-video", "grok-imagine-video-1.5"
XAI_ASPECT_RATIOS = tuple(sorted({"1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"}))
XAI_RESOLUTIONS = ("480p", "720p")
XAI_MAX_REFERENCES = 7


def xai(config: Mapping[str, object]) -> Backend:
    notice = Storage.read(config, "video_gen").notice()
    return Backend("xai", frozenset({"text", "image"}), XAI_ASPECT_RATIOS, XAI_RESOLUTIONS, 1, 15, frozenset({"seed"}),
                   XAI_MAX_REFERENCES, (Model(XAI_TEXT_MODEL, frozenset({"text", "image"})),
                                        Model(XAI_IMAGE_MODEL, frozenset({"image"}))),
                   XAI_TEXT_MODEL, (XAI_CHAINING, *((f"storage: {notice}",) if notice else ())))


@dataclass(frozen=True, slots=True)
class Selection:
    """`video_gen.provider` and `video_gen.model`, blanks read as unset."""

    provider: str | None
    model: str | None

    @classmethod
    def read(cls, config: Mapping[str, object]) -> Selection:
        section = as_object(config.get("video_gen")) or {}
        provider, model = section.get("provider"), section.get("model")
        return cls(provider.strip() if isinstance(provider, str) and provider.strip() else None,
                   model.strip() if isinstance(model, str) and model.strip() else None)


def _available(config: Mapping[str, object], environ: Mapping[str, str], home: Path) -> tuple[str, ...]:
    found = []
    if xai_access.present(environ, home):
        found.append("xai")
    if environ.get("DEEPINFRA_API_KEY", "").strip():
        found.append("deepinfra")
    if media_route(home, environ):
        found.append("openrouter")
    selection = Selection.read(config)
    section = as_object(config.get("video_gen")) or {}
    managed = parse_bool(section.get("use_gateway")) or selection.provider == "nous"
    if environ.get("FAL_KEY", "").strip() and not managed:
        found.append("fal")
    elif (managed or selection.provider is None) and login_present(home, "nous"):
        found.append("fal")
    return tuple(found)


def _fal(config: Mapping[str, object], environ: Mapping[str, str]) -> Backend:
    section = as_object(config.get("video_gen")) or {}
    scoped = as_object(section.get("fal")) or {}
    choices = (Selection.read(config).model, environ.get("FAL_VIDEO_MODEL"), as_str(scoped.get("model")))
    name = next((key for value in choices if value and (key := models.fal_name(value.strip()))), models.FAL_DEFAULT)
    family = models.families()[name]
    modalities = frozenset(k for k, v in (("text", family.text_endpoint), ("image", family.image_endpoint)) if v)
    flags = frozenset(k for k, v in (("audio", family.audio), ("seed", family.seed),
                                      ("negative_prompt", family.negative), ("upscale", True)) if v)
    durations = family.durations or (1,)
    notes = (("audio: native stereo audio is generated with every video (always on; no toggle) — "
              "describe the desired sound in the prompt",) if family.audio_native and not family.audio else ())
    return Backend("fal", modalities, family.aspect_ratios, family.resolutions, min(durations), max(durations),
                   flags, 0, (Model(name, modalities),), name, notes)


def _router(model: str, home: Path, environ: Mapping[str, str]) -> Backend:
    route = media_route(home, environ)
    base = route.endpoint.url.rstrip("/") if route else "https://openrouter.ai/api/v1"
    row = models.cached_model(home, base, model)
    modalities = frozenset(("text", "image") if row.image else ("text",))
    flags = frozenset(k for k, enabled in (("audio", row.audio), ("seed", row.seed)) if enabled or not row.durations)
    return Backend("openrouter", modalities, row.ratios or (*COMMON_ASPECT_RATIOS, "9:21"),
                   row.resolutions or tuple(models.HEIGHTS), min(row.durations or (1,)), max(row.durations or (30,)),
                   flags, 3, (Model(model, modalities),), models.ROUTER_DEFAULT, ())


def active(config: Mapping[str, object], environ: Mapping[str, str], home: str | os.PathLike[str]) -> Backend | None:
    selection = Selection.read(config)
    name = selection.provider
    if not name:
        candidates = _available(config, environ, Path(home))
        if len(candidates) != 1:
            return None
        name = candidates[0]
    match name:
        case "xai":
            return xai(config)
        case "fal" | "nous":
            return _fal(config, environ)
        case "openrouter":
            return _router(selection.model or models.ROUTER_DEFAULT, Path(home), environ)
        case "deepinfra":
            return Backend(name, frozenset(("text", "image")), ("16:9", "9:16", "1:1"), ("480p", "720p", "1080p"),
                           1, 10, frozenset(("negative_prompt", "seed")), 0, (), "", ())
        case _:
            return None


def render(fn: Mapping[str, JsonValue], backend: Backend | None, selection: Selection) -> JsonObject:
    """The description and parameters for *backend* and its configured model; enums and duration bounds tighten
    to them."""
    base = as_object(as_object(fn.get("parameters")) or {}) or {}
    static = as_object(base.get("properties")) or {}
    parts = [GENERIC]
    if backend is None:
        return _schema(fn, "\n".join([*parts, NO_BACKEND]), {"prompt": static["prompt"]})
    wanted = selection.model or backend.default_model
    model = next((m for m in backend.models if m.id == wanted), None)
    modalities = model.modalities if model is not None else frozenset()
    if "image" in modalities and "text" not in modalities:
        parts.append("- this model is image-to-video only — image_url is REQUIRED; text-only calls will be rejected")
    elif "text" in modalities and "image" not in modalities:
        parts.append("- this model is text-to-video only — image_url is not supported")
    effective = modalities or backend.modalities
    if "image" in effective and "text" not in effective:
        parts.append("- image-to-video only: image_url is REQUIRED")
    elif "image" not in effective:
        parts.append("- text-to-video only (no image input)")
    parts.extend(f"- {note}" for note in backend.notes)
    properties: JsonObject = {"prompt": static["prompt"]}
    if "image" in effective:
        properties["image_url"] = {"type": "string", "description": "Still image to animate (image-to-video): a public "
                                                                    "HTTPS URL or a local file path. Omit for "
                                                                    "text-to-video."}
        if backend.max_reference_images > 0:
            properties["reference_image_urls"] = {
                "type": "array", "items": {"type": "string"}, "maxItems": backend.max_reference_images,
                "description": "Reference images, as public HTTPS URLs or local file paths (style or character refs)."}
    duration = dict(as_object(static.get("duration")) or {})
    duration.update(minimum=backend.min_duration, maximum=backend.max_duration,
                    description="Video duration in seconds. Omit for the provider default.")
    properties["duration"] = duration
    for key, values in (("aspect_ratio", backend.aspect_ratios), ("resolution", backend.resolutions)):
        param = dict(as_object(static.get(key)) or {})
        if values:
            param["enum"] = list[JsonValue](values)
        properties[key] = param
    for flag, key, param in _FLAGGED:
        if flag in backend.flags:
            properties[key] = copy.deepcopy(param)
    return _schema(fn, "\n".join(parts), properties)


def _schema(fn: Mapping[str, JsonValue], description: str, properties: JsonObject) -> JsonObject:
    return {**fn, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": ["prompt"]}}


# --- what the spec rows name ------------------------------------------------------------------------------


def generation_available(ctx: SurfaceContext) -> bool:
    return bool(_available(ctx.config.data, ctx.environ, Path(availability.home_path(ctx))))


def xai_tools_available(ctx: SurfaceContext) -> bool:
    """`video_gen.provider` is `xai` and xAI credentials are present (the edit and extend tools)."""
    return Selection.read(ctx.config.data).provider == "xai" and xai_access.present(ctx.environ, availability.home_path(ctx))


def render_schema(fn: Mapping[str, JsonValue], rctx: RenderContext) -> JsonObject:
    """video_generate's description and parameters for the active backend and its configured model."""
    surface = rctx.surface
    return render(fn, active(surface.config.data, surface.environ, availability.home_path(surface)),
                  Selection.read(surface.config.data))
