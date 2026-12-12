"""xAI Grok Imagine video: text-, image- and reference-to-video for video_generate, and the xai_video_edit /
xai_video_extend tools.

One job shape for all three: POST `/videos/{generations|edits|extensions}` with an idempotency key, poll
`/videos/{request_id}` every 5 s until a terminal status (four minutes at most), and report the stored
public HTTPS MP4 (xAI Imagine storage, on by default) else xAI's temporary URL. Credentials are the xAI
login, else `XAI_API_KEY` (`web.xai.credentials`). Unsupported aspect ratios and resolutions fall back to
the defaults rather than failing.
"""

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from hermes.core.json import JsonObject, JsonValue, as_object, as_str, parse_object
from hermes.core.units import seconds
from hermes.tools.media import imagine
from hermes.tools.media.video import shapes
from hermes.tools.net import DIRECT, Endpoints, Http, HttpError
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import video_capabilities as caps
from hermes.tools.web import xai
from hermes.tools.web.settings import WebSettings

logger = logging.getLogger(__name__)

DEFAULT_DURATION, EXTEND_DURATION = 8, 6
POLL_INTERVAL, POLL_LIMIT = seconds(5.0), 240
_TERMINAL = frozenset({"done", "failed", "error", "expired", "cancelled"})
_IMAGE_MODEL_ALIASES = frozenset({"grok-imagine-video-1.5-preview", "grok-imagine-video-1.5-2026-05-30"})
_AUTH = ("No xAI credentials found. Sign in via `hermes auth add xai-oauth` (SuperGrok / Premium+) or set XAI_API_KEY "
         "from https://console.x.ai/.")
_HINT = "(e.g. the `image`/`public_url` from a prior Imagine result)"
_FILE_KEYS = ("filename", "expires_at", "public_url_expires_at", "public_url_error", "storage_error")
_NOT_CONFIGURED = ("xAI video edit/extend tools require `video_gen.provider` to be configured as `xai` via `hermes "
                   "tools` -> Video Generation.")
_NOT_PUBLIC = "video_url must be a public HTTPS MP4 URL (the `video`/`public_url` from a prior Imagine result)"


@dataclass(frozen=True, slots=True)
class Job:
    """One request to xAI's videos API and what the result reports about it."""

    endpoint: str              # generations | edits | extensions
    payload: JsonObject
    operation: str             # generate | edit | extend
    modality: str              # text | image | reference | edit | extend
    aspect_ratio: str
    duration: int
    resolution: str | None     # reported for a generation only


class Failed(Exception):
    """An error result the model reads (`shapes.failure` fields)."""

    def __init__(self, error: str, error_type: str, model: str = "") -> None:
        super().__init__(error)
        self.error_type, self.model = error_type, model


def clamp(duration: int | None, *, references: bool = False, most: int = 15, default: int = DEFAULT_DURATION) -> int:
    """Into `[1, most]`; reference-to-video stops at 10 s."""
    return min(max(1, min(most, duration if duration is not None else default)), 10 if references else most)


def _model_for(configured: str, modality: str) -> str:
    """The configured model, except that image-to-video always takes the 1.5 model and a text or reference
    call configured with it goes to the text model (1.5 refuses text-only generation)."""
    if modality == "image":
        return caps.XAI_IMAGE_MODEL
    requested = configured.strip()
    if not requested or requested == caps.XAI_IMAGE_MODEL or requested in _IMAGE_MODEL_ALIASES:
        return caps.XAI_TEXT_MODEL
    return requested


def _image_input(ref: str) -> JsonObject | None:
    return {"url": ref} if ref.lower().startswith(("http://", "https://", "data:image/")) else None


@dataclass(frozen=True, slots=True)
class Generation:
    """video_generate's arguments as the xAI backend reads them (sources already inlined)."""

    prompt: str
    model: str                 # `video_gen.model`, else the backend's default
    image_url: str | None
    references: tuple[str, ...]
    duration: int | None
    aspect_ratio: str
    resolution: str


def generation_job(r: Generation) -> Job:
    """The request, or `Failed` in `main`'s order of checks."""
    image = _image_input(r.image_url) if r.image_url else None
    refs = [_image_input(u.strip()) for u in r.references if u.strip()]
    for bad, message, kind in (
        (r.image_url and image is None, f"image_url must be a public HTTPS URL or data URI {_HINT}",
         "invalid_image_url"),
        (not all(refs), f"reference_image_urls must be public HTTPS URLs or data URIs {_HINT}",
         "invalid_reference_image_urls"),
        (not r.prompt, "prompt is required for xAI video generation", "missing_prompt"),
        (len(refs) > caps.XAI_MAX_REFERENCES,
         f"reference_image_urls supports at most {caps.XAI_MAX_REFERENCES} images on xAI", "too_many_references"),
        (image is not None and refs, "image_url and reference_image_urls cannot be combined on xAI",
         "conflicting_inputs"),
    ):
        if bad:
            raise Failed(message, kind)
    aspect = r.aspect_ratio.strip() or caps.DEFAULT_ASPECT_RATIO
    aspect = aspect if aspect in caps.XAI_ASPECT_RATIOS else caps.DEFAULT_ASPECT_RATIO
    resolution = r.resolution.strip().lower() or caps.DEFAULT_RESOLUTION
    resolution = resolution if resolution in caps.XAI_RESOLUTIONS else caps.DEFAULT_RESOLUTION
    modality = "reference" if refs else "image" if image is not None else "text"
    # Reference-to-video exists on the text model only.
    model = caps.XAI_TEXT_MODEL if refs else _model_for(r.model, modality)
    duration = clamp(r.duration, references=bool(refs))
    payload: JsonObject = {"model": model, "prompt": r.prompt, "duration": duration, "aspect_ratio": aspect,
                           "resolution": resolution}
    if image is not None:
        payload["image"] = image
    if refs:
        payload["reference_images"] = list[JsonValue](refs)
    return Job("generations", payload, "generate", modality, aspect, duration, resolution)


def mutation_job(operation: str, prompt: str, video_url: str, duration: int) -> Job:
    endpoint = "edits" if operation == "edit" else "extensions"
    payload: JsonObject = {"model": caps.XAI_TEXT_MODEL, "prompt": prompt, "video": {"url": video_url}}
    if endpoint == "extensions":
        payload["duration"] = duration
    return Job(endpoint, payload, operation, operation, caps.DEFAULT_ASPECT_RATIO, duration, None)


def run(ctx: ToolContext, label: str, prompt: str, build: Callable[[], Job], endpoints: Endpoints = DIRECT,
        *, model: str | None = None, aspect_ratio: str = caps.DEFAULT_ASPECT_RATIO) -> JsonObject:
    """Credentials, the job, its result. A failure past the checks is `api_error` naming the configured *model*
    and the *aspect_ratio* asked for, as `main` reports it."""
    key, base = xai.credentials(WebSettings.read(ctx))
    if not key:
        return shapes.failure(_AUTH, "auth_required", "xai", prompt=prompt)
    try:
        job = build()
    except Failed as failed:
        return shapes.failure(str(failed), failed.error_type, "xai", model=failed.model, prompt=prompt)
    try:
        return _submit(ctx, endpoints.url(base.rstrip("/")), key, job)
    except Failed as failed:
        return shapes.failure(str(failed), failed.error_type, "xai", model=failed.model,
                              prompt=as_str(job.payload.get("prompt")) or "")
    except (HttpError, OSError, ValueError) as error:
        logger.warning("xAI video %s failed: %s", label, error)
        detail = error.described() if isinstance(error, HttpError) else str(error)
        return shapes.failure(f"xAI video {label} failed: {detail}", "api_error", "xai",
                              model=model or caps.XAI_TEXT_MODEL, prompt=prompt, aspect_ratio=aspect_ratio)


def _submit(ctx: ToolContext, base: str, key: str, job: Job) -> JsonObject:
    config = ctx.config.data if isinstance(ctx.config.data, Mapping) else {}
    storage = imagine.Storage.read(config, "video_gen")
    options = storage.options("hermes-xai-video", "mp4")
    notice = imagine.first_notice(ctx, storage) if options is not None else None
    payload = {**job.payload, **({"storage_options": options} if options is not None else {})}
    model = as_str(payload.get("model")) or ""
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": shapes.user_agent()}
    http = Http(ctx.environ, cancel=ctx.cancel, timeout=seconds(60.0))
    try:
        reply = http.post(f"{base}/videos/{job.endpoint}", json_body=payload, redirects=0,
                          headers={**headers, "x-idempotency-key": str(uuid.uuid4())})
    except HttpError as error:
        detail = error.text()[:500] or error.described()
        raise Failed(f"xAI submit failed ({error.status}): {detail}", "api_error", model) from error
    request_id = as_str(parse_object(reply.body).get("request_id"))
    if not request_id:
        raise ValueError("xAI video response did not include request_id")
    body, status = _poll(ctx, http, f"{base}/videos/{request_id}", headers, model)
    if status != "done":
        problem = as_object(body.get("error")) or {}
        message = as_str(problem.get("message")) or as_str(body.get("message"))
        raise Failed(message or f"xAI video request ended with status '{status}'", f"xai_{status}", model)
    video = as_object(body.get("video")) or {}
    stored = as_object(video.get("file_output")) or {}
    public, temporary = (v.strip() if isinstance(v, str) else None
                         for v in (stored.get("public_url"), video.get("url")))
    reported = as_str(body.get("model")) or model
    if not (public or temporary):
        raise Failed("xAI video request completed without a video URL", "empty_response", reported)
    extra: JsonObject = {"request_id": request_id, "operation": job.operation, "storage_enabled": storage.enabled}
    extra.update({k: v for k, v in (("resolution", job.resolution), ("storage_notice", notice),
                                    ("public_url", public),
                                    ("temporary_url", temporary if public and temporary != public else None)) if v})
    extra.update({k: stored[k] for k in _FILE_KEYS if k in stored})
    if body.get("usage"):
        extra["usage"] = body["usage"]
    duration = video.get("duration") or job.duration
    return shapes.success(public or temporary or "", reported, as_str(payload.get("prompt")) or "", job.modality,
                          job.aspect_ratio, duration, "xai", extra)


def _poll(ctx: ToolContext, http: Http, url: str, headers: Mapping[str, str], model: str) -> tuple[JsonObject, str]:
    waited = 0
    while waited < POLL_LIMIT:
        body = parse_object(http.get(url, headers=headers, timeout=seconds(30.0), redirects=0).body)
        status = (as_str(body.get("status")) or "").lower()
        if status in _TERMINAL:
            return body, status
        ctx.cancel.wait(POLL_INTERVAL)
        ctx.cancel.check()
        waited += int(POLL_INTERVAL)
    raise Failed(f"Timed out waiting for xAI video request after {POLL_LIMIT}s", "timeout", model)


# --- the edit and extend tools -------------------------------------------------------------------------------


def _configured(ctx: ToolContext) -> bool:
    config = ctx.config.data if isinstance(ctx.config.data, Mapping) else {}
    return caps.Selection.read(config).provider == "xai"


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _mutate(args: Mapping[str, object], ctx: ToolContext, operation: str, duration: int,
            endpoints: Endpoints) -> str:
    prompt, video_url = _text(args.get("prompt")), _text(args.get("video_url"))
    if not prompt:
        return shapes.refusal(f"prompt is required for xAI video {operation}")
    if not (video_url and video_url.lower().startswith(("http://", "https://"))):
        return shapes.refusal(_NOT_PUBLIC)
    if not _configured(ctx):
        return shapes.dumps({"success": False, "error": _NOT_CONFIGURED, "error_type": "provider_not_configured",
                             "provider": "xai"})
    return shapes.dumps(run(ctx, operation, prompt, lambda: mutation_job(operation, prompt, video_url, duration),
                            endpoints))


def xai_video_edit(args: Mapping[str, object], ctx: ToolContext) -> str:
    return xai_video_edit_with(args, ctx, DIRECT)


def xai_video_edit_with(args: Mapping[str, object], ctx: ToolContext, endpoints: Endpoints) -> str:
    return _mutate(args, ctx, "edit", DEFAULT_DURATION, endpoints)


def xai_video_extend(args: Mapping[str, object], ctx: ToolContext) -> str:
    return xai_video_extend_with(args, ctx, DIRECT)


def xai_video_extend_with(args: Mapping[str, object], ctx: ToolContext, endpoints: Endpoints) -> str:
    raw = args.get("duration")
    asked = None if raw is None or isinstance(raw, bool) else shapes.as_int(raw)
    return _mutate(args, ctx, "extend", clamp(asked, most=10, default=EXTEND_DURATION), endpoints)
