"""Krea: Krea 3 (edits the pictures it is given) and Krea 2 Medium / Large / Medium Turbo (copies their
look as style references), over Krea's asynchronous API: submit a job, poll `/jobs/{id}` until it
ends, optionally run Enhance on the result, cache the image under `cache/generated/images/`.

Direct with `KREA_API_KEY`, or through the Nous Tool Gateway's Krea route with the Nous token (the
caller decides which and passes the `Account`). The model is the first Krea id among
`image_gen.model`, `KREA_IMAGE_MODEL`, `image_gen.krea.model`, else Krea 2 Medium.
"""

import base64
import logging
import mimetypes
import socket
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from hermes.core import units
from hermes.model import Cancel, Cancelled
from hermes.tools.files.paths import expand, read_block_error
from hermes.tools.files.paths import resolve as resolve_path
from hermes.tools.media.image.providers import Request, failure, materialize, success
from hermes.tools.net import DIRECT, Endpoints, Http, HttpError
from hermes.tools.registry.types import ToolContext

logger = logging.getLogger(__name__)

BASE = "https://api.krea.ai"
PROMPT_REQUIRED = "Prompt is required and must be a non-empty string"
NO_KEY = ("KREA_API_KEY not set. Run `hermes tools` → Image Generation → Krea to configure, get a key at "
          "https://www.krea.ai/settings/api-tokens, or sign in to a Nous account with the managed Krea gateway "
          "enabled (`hermes setup`).")
_USER_AGENT = "Hermes-Agent/1.0 (krea-image-gen)"
_RATIOS = {"landscape": "16:9", "square": "1:1", "portrait": "9:16"}
_SLIDERS = ("intensity", "complexity", "movement")
_CREATIVITY = frozenset({"raw", "low", "medium", "high"})
_MAX_STYLE_REFS, _MAX_EDIT_SOURCES = 10, 4      # the managed gateway caps Krea 3 at 4; one cap for both routes
_LOCAL_BUDGET = 3 * 1024 * 1024                 # base64 grows a third; the gateway refuses bodies over ~4.5 MB
_ENHANCE = "/generate/enhance/krea/enhance"
_DEADLINE_S, _FIRST_S, _CEILING_S, _BACKOFF = 180.0, 2.0, 5.0, 1.3
_RETRYABLE = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class Model:
    path: str           # the submit path
    edits: bool         # Krea 3: the pictures are edited, not copied for their look


type KreaModel = Literal["krea-3", "krea-2-medium", "krea-2-large", "krea-2-medium-turbo"]

DEFAULT: KreaModel = "krea-2-medium"
MODELS: dict[KreaModel, Model] = {
    "krea-3": Model("/generate/image/krea/krea-3", True),
    "krea-2-medium": Model("/generate/image/krea/krea-2/medium", False),
    "krea-2-large": Model("/generate/image/krea/krea-2/large", False),
    "krea-2-medium-turbo": Model("/generate/image/krea/krea-2/medium-turbo", False),
}


@dataclass(frozen=True, slots=True)
class Account:
    base: str
    token: str
    managed: bool       # the Nous gateway: each submit carries a fresh idempotency key (one billed run)


class Clock(Protocol):
    def now(self) -> float: ...
    def sleep(self, seconds: float, cancel: Cancel) -> None: ...


class SystemClock:
    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float, cancel: Cancel) -> None:
        if cancel.wait(units.seconds(seconds)):
            cancel.check()


SYSTEM = SystemClock()


class Failed(Exception):
    """A user-facing failure; `eligible` (set by submit only) says whether no job can exist."""

    def __init__(self, message: str, error_type: str, eligible: bool | None = None) -> None:
        super().__init__(message)
        self.message, self.error_type, self.eligible = message, error_type, eligible


def _section(ctx: ToolContext) -> Mapping[str, Any]:
    image_gen = ctx.config.get("image_gen")
    found = image_gen.get("krea") if isinstance(image_gen, Mapping) else None
    return found if isinstance(found, Mapping) else {}


def model_for(ctx: ToolContext, explicit: str | None) -> KreaModel:
    image_gen = ctx.config.get("image_gen")
    top = image_gen.get("model") if isinstance(image_gen, Mapping) else None
    for candidate in (explicit, ctx.environ.get("KREA_IMAGE_MODEL"), _section(ctx).get("model"), top):
        if isinstance(candidate, str) and (known := _known(candidate.strip())) is not None:
            return known
    return DEFAULT


def _known(name: str) -> KreaModel | None:
    return next((model for model in MODELS if model == name), None)


def generate(ctx: ToolContext, r: Request, account: Account | None, endpoints: Endpoints = DIRECT,
             clock: Clock = SYSTEM) -> dict[str, Any]:
    if not r.prompt:
        return failure(PROMPT_REQUIRED, "invalid_argument", "krea", r, prompt="")
    if account is None:
        return failure(NO_KEY, "auth_required", "krea", r, prompt="")
    model_id = model_for(ctx, r.model)
    try:
        return _run(ctx, r, account, model_id, endpoints, clock)
    except Failed as error:
        out = failure(error.message, error.error_type, "krea", r, model_id)
        if error.eligible is not None:
            out["fallback_eligible"] = error.eligible
        return out


def _run(ctx: ToolContext, r: Request, account: Account, model_id: KreaModel, endpoints: Endpoints,
         clock: Clock) -> dict[str, Any]:
    model = MODELS[model_id]
    body = _edit_body(ctx, r) if model.edits else _style_body(ctx, r)
    job_id = _submit(ctx, account, endpoints.url(account.base + model.path), body, model_id)
    job = _poll(ctx, account, endpoints, job_id, clock)
    url = _finished_url(job, job_id)
    upscaled = False
    if _upscale(ctx, r):
        if enhanced := _enhance(ctx, account, endpoints, clock, url, r.prompt):
            url, upscaled = enhanced, True
        else:
            logger.warning("Krea Enhance pass failed — returning native-resolution image")
    image = materialize(ctx, {"url": url}, f"krea_{model_id}") or url
    extra: dict[str, Any] = {"resolution": body["resolution"], "job_id": job_id, "upscaled": upscaled}
    for key, name in (("aspect_ratio", "krea_aspect_ratio"), ("creativity", "creativity"),
                      ("thinking_mode", "thinking_mode")):
        if key in body:
            extra[name] = body[key]
    if upscaled:
        extra["upscale_factor"] = 2
    if isinstance(job.get("completed_at"), str):
        extra["completed_at"] = job["completed_at"]
    pictures = bool(body.get("image_style_references") or body.get("image_urls"))
    return success(image, model_id, r, "krea", "image" if pictures else "text", extra)


def _style_body(ctx: ToolContext, r: Request) -> dict[str, Any]:
    """Krea 2: the pictures given are style references (objects; a bare string is a 422)."""
    creativity = next((c.strip().lower() for c in (r.controls.get("creativity"), _section(ctx).get("creativity"))
                       if isinstance(c, str) and c.strip().lower() in _CREATIVITY), "medium")
    body: dict[str, Any] = {"prompt": r.prompt, "aspect_ratio": _RATIOS.get(r.aspect, "1:1"), "resolution": "1K",
                            "creativity": creativity}
    for slider in _SLIDERS:
        value = r.controls.get(slider)
        if isinstance(value, int) and not isinstance(value, bool) and -100 <= value <= 100:
            body[slider] = value
    refs = list(dict.fromkeys(r.sources))[:_MAX_STYLE_REFS]
    if refs:
        body["image_style_references"] = [{"url": url, "strength": 0.6} for url in _inline(ctx, refs)]
    return body


def _edit_body(ctx: ToolContext, r: Request) -> dict[str, Any]:
    """Krea 3: the pictures given are edited. An edit sends no ratio, so the picture keeps its framing."""
    images = _inline(ctx, list(dict.fromkeys(r.sources))[:_MAX_EDIT_SOURCES])
    resolution = str(r.controls.get("resolution") or "").upper()
    body: dict[str, Any] = {"prompt": r.prompt, "resolution": resolution if resolution in ("1K", "2K") else "1K",
                            "thinking_mode": "high" if r.controls.get("thinking") == "high" else "fast"}
    if images:
        body["image_urls"] = images
    else:
        body["aspect_ratio"] = _RATIOS.get(r.aspect, "1:1")
    return body


def _inline(ctx: ToolContext, refs: list[str]) -> list[str]:
    """Local files as `data:` URLs, under the read denylist and one byte budget for all of them."""
    out, total = [], 0
    for ref in refs:
        if ref.lower().startswith(("http://", "https://", "data:")):
            out.append(ref)
            continue
        resolved = resolve_path(ref, ctx)
        if (refusal := read_block_error(ref, resolved, ctx)) is not None:  # before existence: reveal nothing
            raise Failed(refusal, "invalid_image_url")
        if not resolved.is_file():
            raise Failed(f"Reference image not found: {ref}", "invalid_image_url")
        try:
            with resolved.open("rb") as handle:
                data = handle.read(_LOCAL_BUDGET - total + 1)
        except OSError as error:
            raise Failed(f"Reference image unreadable: {ref} ({error})", "invalid_image_url") from error
        total += len(data)
        if total > _LOCAL_BUDGET:
            raise Failed(f"Local reference images total over {_LOCAL_BUDGET / 2**20:g} MB; resize them or pass "
                         "public URLs", "source_too_large")
        mime = mimetypes.guess_type(Path(expand(ref, ctx)).name)[0] or "image/png"
        out.append(f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}")
    return out


def _headers(account: Account, *, json: bool) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {account.token}", "User-Agent": _USER_AGENT}
    if json:
        headers["Content-Type"] = "application/json"
    if account.managed and json:
        headers["x-idempotency-key"] = str(uuid.uuid4())
    return headers


def _vendor_message(error: HttpError) -> str:
    detail = error.json()
    if isinstance(detail, dict):
        found = detail.get("error")
        message = found.get("message") if isinstance(found, dict) else detail.get("message") or detail.get("detail")
        if message:
            return str(message)
    return error.text()[:300]


def _submit(ctx: ToolContext, account: Account, url: str, body: dict[str, Any], model_id: KreaModel) -> str:
    """The job id. A failure is fallback-eligible only when no job can exist: nothing answered, or the
    gateway's 429 (documented as "no job was created")."""
    try:
        reply = Http(ctx.environ, cancel=ctx.cancel, timeout=30.0).post(
            url, json_body=body, headers=_headers(account, json=True))
    except HttpError as error:
        message, eligible = _vendor_message(error), error.status == 429
        if account.managed and 400 <= error.status < 500:
            hint = ("Krea's shared-key concurrency cap was hit — retry shortly." if error.status == 429 else
                    f"Model '{model_id}' may not be enabled/priced on the Nous Portal's Krea gateway. Set "
                    "KREA_API_KEY to use Krea directly, or pick a different model via `hermes tools` → Image "
                    "Generation.")
            raise Failed(f"Nous Subscription Krea gateway rejected '{model_id}' (HTTP {error.status}): {message}. "
                         f"{hint}", "api_error", eligible) from error
        raise Failed(f"Krea image generation failed ({error.status}): {message}", "api_error", eligible) from error
    except TimeoutError as error:
        raise Failed("Krea submit timed out (30s)", "timeout", False) from error
    except OSError as error:
        unreached = isinstance(error, ConnectionRefusedError | socket.gaierror)
        raise Failed(f"Krea connection error: {error}", "connection_error", unreached) from error
    try:
        answer = reply.json()
    except ValueError as error:
        raise Failed(f"Krea returned invalid JSON on submit: {error}", "invalid_response", False) from error
    job_id = answer.get("job_id") if isinstance(answer, dict) else None
    if not isinstance(job_id, str) or not job_id:
        raise Failed("Krea submit response missing job_id", "invalid_response")
    return job_id


def _terminal(job: Any) -> bool:
    """`completed_at` also ends a job whose status is one Krea added after this was written."""
    return isinstance(job, dict) and (job.get("status") in ("completed", "failed", "cancelled")
                                      or bool(job.get("completed_at")))


def _poll(ctx: ToolContext, account: Account, endpoints: Endpoints, job_id: str, clock: Clock) -> dict[str, Any]:
    """The job once it ends: every 2 s backing off to 5 s, for at most Krea's own 3-minute tool timeout.
    A transient answer is retried until then; a permanent 4xx ends at once."""
    url = endpoints.url(f"{account.base}/jobs/{job_id}")
    http = Http(ctx.environ, cancel=ctx.cancel, timeout=30.0)
    interval, deadline, last = _FIRST_S, clock.now() + _DEADLINE_S, None
    while True:
        clock.sleep(interval, ctx.cancel)
        interval = min(interval * _BACKOFF, _CEILING_S)
        try:
            job = http.get(url, headers=_headers(account, json=False)).json()
        except HttpError as error:
            if error.status not in _RETRYABLE or clock.now() >= deadline:
                raise Failed(f"Krea poll failed ({error.status}) for job {job_id}", "api_error") from error
            continue
        except ValueError as error:
            if clock.now() >= deadline:
                raise Failed(f"Krea poll returned invalid JSON: {error}", "invalid_response") from error
            continue
        except OSError as error:
            if clock.now() >= deadline:
                raise Failed(f"Krea poll timed out for job {job_id}: {error}", "timeout") from error
            continue
        if isinstance(job, dict) and isinstance(job.get("status"), str):
            last = job["status"]
        if _terminal(job):
            return job
        if clock.now() >= deadline:
            raise Failed(f"Krea job {job_id} did not complete within {int(_DEADLINE_S)}s (last status: "
                         f"{last or 'unknown'})", "timeout")


def _first_url(job: Mapping[str, Any]) -> str | None:
    result = job.get("result")
    if not isinstance(result, dict):
        return None
    urls = result.get("urls")
    for candidate in [*(urls if isinstance(urls, list) else []), result.get("url")]:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _finished_url(job: Mapping[str, Any], job_id: str) -> str:
    result = job.get("result")
    if job.get("status") == "failed":
        reason = result.get("error") if isinstance(result, dict) else None
        raise Failed(f"Krea job {job_id} failed: {reason or 'unknown error'}", "api_error")
    if job.get("status") == "cancelled":
        raise Failed(f"Krea job {job_id} was cancelled", "cancelled")
    if not isinstance(result, dict):
        raise Failed("Krea job completed but result was missing", "empty_response")
    if (url := _first_url(job)) is None:
        raise Failed("Krea result contained no image URL", "empty_response")
    return url


def _upscale(ctx: ToolContext, r: Request) -> bool:
    """The call's `upscale`, else `image_gen.krea.upscale`; off by default (it degraded output)."""
    if r.upscale is not None:
        return r.upscale
    configured = _section(ctx).get("upscale")
    return configured if isinstance(configured, bool) else False


def _enhance(ctx: ToolContext, account: Account, endpoints: Endpoints, clock: Clock, image_url: str,
             prompt: str) -> str | None:
    """Krea Enhance (2x) of the result, or None: a failed upscale never costs the generated image."""
    body = {"image_url": image_url, "image_scaling_factor": 2, "prompt": prompt}
    try:
        answer = Http(ctx.environ, cancel=ctx.cancel, timeout=30.0).post(
            endpoints.url(account.base + _ENHANCE), json_body=body, headers=_headers(account, json=True)).json()
        job_id = answer.get("job_id") if isinstance(answer, dict) else None
        if not isinstance(job_id, str) or not job_id:
            logger.warning("Krea Enhance submit response missing job_id")
            return None
        job = _poll(ctx, account, endpoints, job_id, clock)
    except Cancelled:
        raise
    except Exception as error:
        logger.warning("Krea Enhance failed: %s", error)
        return None
    if job.get("status") in ("failed", "cancelled"):
        logger.warning("Krea Enhance job %s did not complete successfully", job_id)
        return None
    return _first_url(job)
