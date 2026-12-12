"""video_analyze: the auxiliary vision model watches a video and answers the question.

The video is a file (any path when the terminal runs on this host; under a sandboxed backend only the
media caches under the profile home) or an http(s) URL (the SSRF guard and the website blocklist on
every hop, a 50 MB cap). Its type is its extension, as the providers that take video ask for. It goes
to the model as one `video_url` data-URL part of a 50 MB ceiling, on the `vision` side task's route
with the video model (`auxiliary.video.model`, else `auxiliary.vision.model`, else
`AUXILIARY_VIDEO_MODEL` / `AUXILIARY_VISION_MODEL`). A download is held in memory and never written,
so no call leaves a file in the cache.
"""

import base64
import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path

from hermes.core.units import ByteCount, byte_count, seconds
from hermes.model import ModelError, RouteError
from hermes.tools.files.paths import read_block_error
from hermes.tools.files.paths import resolve as resolve_path
from hermes.tools.media.vision import source as _source
from hermes.tools.media.vision.handler import Ask, side_model
from hermes.tools.net import HttpError, UrlPolicy
from hermes.tools.registry.types import ToolContext
from hermes.tools.specs import availability

logger = logging.getLogger(__name__)

PROMPT = ("Fully describe and explain everything happening in this video, including visual content, motion, audio "
          "cues, text overlays, and scene transitions. Then answer the following question:\n\n{question}")
# Extension -> the type the provider is told; avi and mkv go as mp4.
MIME = {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/mov", ".avi": "video/mp4", ".mkv": "video/mp4",
        ".mpeg": "video/mpeg", ".mpg": "video/mpeg"}
MAX_PAYLOAD = byte_count(50 * 1024 * 1024)
TIMEOUT = seconds(180.0)
_DOWNLOAD_TIMEOUT = seconds(60.0)
_ACCEPT = "video/*,*/*;q=0.8"
_BILLING = ("402", "insufficient", "payment required", "credits", "billing")
_RULES = (
    (_BILLING, "Insufficient credits or payment required. Please top up your API provider account and try again. "
               "Error: {e}"),
    (("does not support", "not support video", "content_policy", "multimodal", "unrecognized request argument",
      "video input", "video_url"),
     "The model does not support video analysis or the request was rejected. Ensure you're using a video-capable "
     "model (e.g. google/gemini-2.5-flash). Error: {e}"),
    (("too large", "payload", "413", "content_too_large", "request_too_large", "exceeds", "size limit"),
     "The video is too large for the API. Try compressing or trimming the video (max ~50 MB). Error: {e}"),
)
# What can go wrong between the arguments and the answer; anything else is a bug for the dispatcher.
_FAILURES = (ValueError, OSError, HttpError, ModelError, RouteError, _source.SourceError)


def video_model(ctx: ToolContext) -> str | None:
    """The first `auxiliary.video.model` / `auxiliary.vision.model` that is set; a blank one stops the search
    there and the environment names the model."""
    aux = availability.section(ctx, "auxiliary")
    for name in ("video", "vision"):
        section = aux.get(name)
        model = section.get("model") if isinstance(section, dict) else None
        if model:
            if str(model).strip():
                return str(model).strip()
            break
    return next((v for v in (availability.env(ctx, e).strip() for e in ("AUXILIARY_VIDEO_MODEL",
                                                                         "AUXILIARY_VISION_MODEL")) if v), None)


def video_analyze(args: Mapping[str, object], ctx: ToolContext) -> str:
    ask = side_model(ctx, video_model, default_timeout=TIMEOUT, min_timeout=TIMEOUT)
    return analyze(args, ctx, ask)


def analyze(args: Mapping[str, object], ctx: ToolContext, ask: Ask) -> str:
    source, question = args.get("video_url", ""), args.get("question", "")
    prompt = PROMPT.format(question=question)
    if ctx.cancel.is_set:
        return json.dumps({"error": "Interrupted", "success": False})
    try:
        analysis = _watch(str(source or ""), prompt, ctx, ask)
    except _FAILURES as error:
        logger.error("Error analyzing video: %s", error, exc_info=True)
        text = str(error).lower()
        template = next((tpl for hints, tpl in _RULES if any(h in text for h in hints)),
                        "There was a problem with the request and the video could not be analyzed. Error: {e}")
        return _result(success=False, error=f"Error analyzing video: {error!s}", analysis=template.format(e=error))
    return _result(success=True,
                   analysis=analysis or "There was a problem with the request and the video could not be analyzed.")


def _result(**fields: object) -> str:
    return json.dumps(fields, indent=2, ensure_ascii=False)


def _watch(source: str, prompt: str, ctx: ToolContext, ask: Ask) -> str:
    url = _data_url(source, ctx)
    messages = [{"role": "user", "content": [{"type": "text", "text": prompt},
                                             {"type": "video_url", "video_url": {"url": url}}]}]
    answer = ask(messages)
    if not answer:
        logger.warning("Empty video response, retrying once")
        answer = ask(messages)
    return answer


def _unsupported(suffix: str) -> str:
    return f"Unsupported video format: '{suffix}'. Supported: {', '.join(sorted(MIME))}"


def _payload_size(mime: str, size: ByteCount) -> ByteCount:
    return byte_count(len(f"data:{mime};base64,") + 4 * ((size + 2) // 3))


def _data_url(source: str, ctx: ToolContext) -> str:
    """The video as a data URL, its size judged before a byte of a file is read."""
    raw = source.removeprefix("file://")
    lowered = source.strip().lower()
    path_like = bool(lowered) and not lowered.startswith(("http://", "https://", "data:"))
    local = availability.terminal_backend(ctx).lower() in ("local", "")
    if path_like and not local:
        suffix = Path(raw).suffix.lower()
        if suffix not in MIME:
            raise ValueError(_unsupported(suffix))
        resolved = _source.on_disk(resolve_path(raw, ctx))
        if not any(resolved.is_relative_to(root) for root in _source.media_roots(ctx)):
            raise ValueError(f"Could not read video from terminal backend: '{Path(os.path.expanduser(raw))}' is not "
                             "reachable inside the sandbox and no active sandbox session is available to read it")
        return _file_url(raw, resolved, ctx)
    if path_like and (resolved := _source.on_disk(resolve_path(raw, ctx))).is_file():
        return _file_url(raw, resolved, ctx)
    policy = UrlPolicy.from_settings(ctx.config, ctx.environ)
    if not lowered.startswith(("http://", "https://")) or policy.refusal(source) is not None:
        raise ValueError("Invalid video source. Provide an HTTP/HTTPS URL or a valid local file path.")
    data = _source.download(source, ctx, accept=_ACCEPT, max_bytes=MAX_PAYLOAD, timeout=_DOWNLOAD_TIMEOUT,
                            label="Video")
    return _encoded("video/mp4", data)


def _file_url(raw: str, resolved: Path, ctx: ToolContext) -> str:
    if not resolved.is_file():
        raise ValueError("Invalid video source. Provide an HTTP/HTTPS URL or a valid local file path.")
    if (refusal := read_block_error(raw, resolved, ctx)) is not None:
        raise PermissionError(refusal)
    mime = MIME.get(Path(raw).suffix.lower())
    if mime is None:
        raise ValueError(_unsupported(Path(raw).suffix))
    size = _payload_size(mime, byte_count(resolved.stat().st_size))
    if size > MAX_PAYLOAD:
        raise ValueError(_too_large(size))
    with resolved.open("rb") as stream:
        return _encoded(mime, stream.read(MAX_PAYLOAD * 3 // 4 + 1))


def _encoded(mime: str, data: bytes) -> str:
    url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
    if len(url) > MAX_PAYLOAD:
        raise ValueError(_too_large(byte_count(len(url))))
    return url


def _too_large(size: ByteCount) -> str:
    return (f"Video too large for API: base64 payload is {size / (1024 * 1024):.1f} MB "
            f"(limit {MAX_PAYLOAD / (1024 * 1024):.0f} MB). Compress or trim the video and retry.")
