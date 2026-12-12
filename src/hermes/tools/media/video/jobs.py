"""OpenRouter and DeepInfra asynchronous video jobs.

The key is selected once per job. Only the fixed provider route gets it. A download redirect or
a temporary delivery URL starts a new, unauthenticated request under the profile's URL policy.
"""

import contextlib
import http.client
import time
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

from hermes.core.fs import atomic_write
from hermes.core.json import JsonObject, as_array, as_object, as_str, parse_object
from hermes.core.secret import Secret
from hermes.core.units import seconds
from hermes.tools.media.video import shapes
from hermes.tools.net import Endpoints, Http, HttpError, TooLarge, UrlPolicy, multipart
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import video_models as models
from hermes.tools.specs.media import media_route

_TERMINAL = {"succeeded", "completed", "failed", "error", "cancelled", "canceled", "expired"}
_FORMATS = {"video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov", "video/x-matroska": "mkv"}
_ERRORS = (OSError, ValueError, http.client.HTTPException, TooLarge, HttpError)
_MAX_BYTES = 200 * 1024 * 1024
_DEFAULT = "https://api.deepinfra.com/v1/openai"


@dataclass(frozen=True, slots=True)
class Submission:
    identifier: str
    body: JsonObject


@dataclass(frozen=True, slots=True)
class Account:
    name: str
    base: str
    key: Secret
    client: Http

    def headers(self) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.key.reveal()}"}
        if self.name == "openrouter":
            headers.update({"HTTP-Referer": "https://github.com/NousResearch/hermes-agent",
                            "X-Title": "Hermes Agent", "Content-Type": "application/json"})
        return headers

    def poll(self, submission: Submission) -> JsonObject:
        url = f"{self.base}/videos/{quote(submission.identifier, safe='')}"
        deadline = time.monotonic() + 900
        interval = 10 if self.name == "openrouter" else 5
        job = {} if self.name == "openrouter" else submission.body
        while True:
            status = str(job.get("status", "unknown")).lower()
            if status in _TERMINAL:
                return job
            if job:
                self.client.cancel.wait(seconds(min(interval, max(0.0, deadline - time.monotonic()))))
            self.client.cancel.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"video job {submission.identifier} did not finish within 900s "
                                   f"(last status={status})")
            result = self.client.get(url, headers=self.headers(), redirects=0, timeout=min(60.0, remaining))
            job = parse_object(result.body)


def _router_model(account: Account, home: Path, model: str, origin: str) -> models.RouterModel:
    """Public catalog, cached five minutes per provider endpoint and profile. Preserve last good data."""
    path = models.snapshot(home, origin)
    with contextlib.suppress(OSError):
        if 0 <= time.time() - path.stat().st_mtime < 300:
            return models.cached_model(home, origin, model)
    try:
        response = account.client.get(f"{account.base}/videos/models", timeout=10, redirects=0)
        if rows := models.catalog(parse_object(response.body)):
            with contextlib.suppress(OSError):
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, response.body, mode=0o600)
            return rows.get(model, models.RouterModel(model))
    except _ERRORS:
        account.client.cancel.check()
    return models.cached_model(home, origin, model)


def _deepinfra_default(account: Account) -> str:
    try:
        response = account.client.get(f"{account.base}/models?filter=true&sort_by=hermes", headers=account.headers(),
                                      timeout=5, redirects=0)
        for row in as_array(parse_object(response.body).get("data")) or []:
            if isinstance(row, dict) and (model := as_str(row.get("id"))):
                meta = as_object(row.get("metadata")) or {}
                if "video-gen" in (as_array(meta.get("tags")) or []):
                    return model
    except _ERRORS:
        account.client.cancel.check()
    return ""


def _ratio(text: str) -> float:
    width, _, height = text.partition(":")
    return float(width) / float(height)


def _nearest(value: str, choices: tuple[str, ...], *, resolution: bool = False) -> str:
    if not choices or value in choices:
        return value
    try:
        if resolution:
            return min((s for s in choices if s in models.HEIGHTS),
                       key=lambda s: abs(models.HEIGHTS[s] - models.HEIGHTS[value]))
        return min(choices, key=lambda s: abs(_ratio(s) - _ratio(value)))
    except (ValueError, ZeroDivisionError, KeyError):
        return choices[0]


def _image(url: str) -> JsonObject:
    return {"type": "image_url", "image_url": {"url": url}}


def router_payload(r: shapes.Generation, model: models.RouterModel) -> JsonObject:
    body: JsonObject = {"model": r.model, "prompt": r.prompt,
                        "aspect_ratio": _nearest(r.aspect_ratio, model.ratios),
                        "resolution": _nearest(r.resolution, model.resolutions, resolution=True)}
    if duration := r.duration:
        body["duration"] = min(model.durations or (duration,), key=lambda d: (abs(d - duration), d))
    if r.image_url:
        body["frame_images"] = [{**_image(r.image_url), "frame_type": "first_frame"}]
    if r.references:
        body["input_references"] = [_image(url) for url in r.references[:3]]
    if r.audio is not None and model.audio:
        body["generate_audio"] = r.audio
    if r.seed is not None and model.seed:
        body["seed"] = r.seed
    return body


def deepinfra_fields(r: shapes.Generation) -> dict[str, str]:
    fields = {"model": r.model, "prompt": r.prompt, "size": r.resolution, "aspect_ratio": r.aspect_ratio}
    if r.duration:
        fields["seconds"] = str(r.duration)
    for name, value in (("image_url", r.image_url), ("negative_prompt", r.negative_prompt), ("seed", r.seed)):
        if value is not None:
            fields[name] = str(value)
    return fields


def _save(ctx: ToolContext, account: Account, submission: Submission, delivery: str) -> str:
    policy = UrlPolicy.from_settings(ctx.config, ctx.environ)
    client = replace(account.client, policy=policy)
    if delivery:
        response = client.get(delivery, max_bytes=_MAX_BYTES, timeout=180)
    else:
        url = f"{account.base}/videos/{quote(submission.identifier, safe='')}/content"
        response = account.client.get(url, headers=account.headers(), redirects=0, max_bytes=_MAX_BYTES,
                                      timeout=180, raise_for_status=False)
        if response.status in (301, 302, 303, 307, 308) and (location := response.headers.get("location")):
            response = client.get(urljoin(url, location), max_bytes=_MAX_BYTES, timeout=180)
        if not 200 <= response.status < 300:
            raise HttpError(response.status, "Download failed", response.body, response.url)
    if not response.body:
        raise ValueError("Video was empty (0 bytes).")
    extension = _FORMATS.get(response.content_type)
    if not extension:
        if account.name == "openrouter":
            raise ValueError(f"Video download returned unexpected Content-Type {response.content_type or '(missing)'}")
        ext = Path(urlsplit(response.url).path).suffix[1:].lower()
        extension = ext if ext in _FORMATS.values() else "mp4"
    folder = ctx.home.path / "cache" / "generated" / "videos"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = folder / f"{account.name}_{stamp}_{uuid.uuid4().hex[:8]}.{extension}"
    atomic_write(path, response.body, mode=0o600)
    return str(path.resolve())


def _delivery(job: JsonObject) -> str:
    for item in as_array(job.get("data")) or []:
        if isinstance(item, dict) and (url := as_str(item.get("url"))):
            return url
    return ""


def generate(ctx: ToolContext, r: shapes.Generation, provider: str, endpoints: Endpoints) -> JsonObject:
    router = provider == "openrouter"
    if router:
        route = media_route(ctx.home.path, ctx.environ)
        if route is None or not route.api_key:
            return shapes.failure("No OpenRouter credential: set OPENROUTER_API_KEY or run "
                                  "`hermes auth add openrouter`",
                                  "missing_credentials", provider, model=r.model, prompt=r.prompt,
                                  aspect_ratio=r.aspect_ratio)
        key, origin = route.api_key, route.endpoint.url.rstrip("/")
    else:
        key = Secret(ctx.environ.get("DEEPINFRA_API_KEY", "").strip())
        origin = (ctx.environ.get("DEEPINFRA_BASE_URL", "").strip() or _DEFAULT).rstrip("/")
        if not key:
            return shapes.failure("DEEPINFRA_API_KEY is not set", "missing_credentials", provider)
    account = Account(provider, endpoints.url(origin), key, Http(ctx.environ, cancel=ctx.cancel, timeout=60))
    ctx.cancel.check()
    if not router and not r.model:
        r = replace(r, model=_deepinfra_default(account))
        if not r.model:
            return shapes.failure("no deepinfra video model available (live catalog empty?)", "no_model", provider)

    def fail(text: str, code: str = "api_error") -> JsonObject:
        return shapes.failure(text.replace(key.reveal(), "[redacted]"), code, provider,
                              model=r.model, prompt=r.prompt, aspect_ratio=r.aspect_ratio)

    try:
        url = f"{account.base}/videos"
        aspect, duration = r.aspect_ratio, r.duration
        if router:
            if any(u and not u.lower().startswith(("https://", "data:image/")) for u in (r.image_url, *r.references)):
                return fail("image inputs must be public HTTPS URLs or data:image/ URLs "
                            "(OpenRouter fetches them itself)", "invalid_request")
            payload = router_payload(r, _router_model(account, ctx.home.path, r.model, origin))
            aspect, duration = as_str(payload["aspect_ratio"]) or "", shapes.as_int(payload.get("duration"))
            res = account.client.post(url, json_body=payload, headers=account.headers(), redirects=0)
        else:
            data, kind = multipart(deepinfra_fields(r))
            res = account.client.post(url, body=data, headers={**account.headers(), "Content-Type": kind}, redirects=0)
        submitted = parse_object(res.body)
        job_id = (as_str(submitted.get("id")) or "").strip()
        if not job_id or job_id in (".", ".."):
            return fail(f"{'OpenRouter' if router else 'DeepInfra'} submit response did not contain a job id")
        submission = Submission(job_id, submitted)
        job = account.poll(submission)
        status = str(job.get("status", "")).lower()
        if status not in ("completed", "succeeded"):
            return fail(str(job.get("error") or f"video job ended with status={status!r}"), "job_failed")
        delivery = "" if router else _delivery(job)
        try:
            video = _save(ctx, account, submission, delivery)
        except _ERRORS:
            ctx.cancel.check()
            if not delivery:
                raise
            video = delivery
        extra: JsonObject = {}
        if router:
            extra["job_id"] = job_id
            if (cost := (as_object(job.get("usage")) or {}).get("cost")) is not None:
                extra["cost"] = cost
        return shapes.success(video, r.model, r.prompt, "image" if r.image_url else "text",
                              aspect, duration, provider, extra)
    except _ERRORS as error:
        ctx.cancel.check()
        if isinstance(error, HttpError):
            problem = as_object((as_object(error.json()) or {}).get("error")) or {}
            detail = as_str(problem.get("message")) or ""
            service = "OpenRouter" if router else "DeepInfra"
            return fail(f"{service} rejected the request (HTTP {error.status}): {detail}")
        return fail(f"{'OpenRouter' if router else 'deepinfra'} video generation failed: {error}")
