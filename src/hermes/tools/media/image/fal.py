"""FAL.ai over its queue API (what the `fal-client` SDK speaks): submit, poll the status until the job
completes, fetch the result. Direct with `FAL_KEY`, or through the Nous Tool Gateway's `fal-queue`
route with the Nous login. Payloads are built from the catalog's per-model whitelist, so a model
never receives an argument it rejects.
"""
from __future__ import annotations

import base64
import io
import logging
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hermes.model import Cancel
from hermes.tools.net import Http, HttpError
from hermes.tools.registry.types import Provisioner

logger = logging.getLogger(__name__)

QUEUE = "https://queue.fal.run"
_POLL_S = 0.5
_SIZE_KEYS = {"image_size_preset": "image_size", "gpt_literal": "image_size", "aspect_ratio": "aspect_ratio"}
INLINE_BUDGET = 3_500_000      # the managed gateway answers 413 above ~4.5 MB of body


class Interrupted(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Queue:
    """Where jobs go and with which key (a FAL key, or the Nous token for the gateway)."""

    origin: str
    key: str
    http: Http

    def run(self, app: str, arguments: Mapping[str, Any], cancel: Cancel) -> Any:
        headers = {"Authorization": f"Key {self.key}", "Content-Type": "application/json",
                   "x-idempotency-key": str(uuid.uuid4())}
        handle = self.http.post(f"{self.origin.rstrip('/')}/{app}", json_body=dict(arguments), headers=headers,
                                timeout=60.0).json()
        status_url, response_url = handle["status_url"], handle["response_url"]
        auth = {"Authorization": f"Key {self.key}"}
        while True:  # the job's events until it completes, then one more status read before the result
            if cancel.is_set:
                raise Interrupted("Image generation interrupted by user — abandoned the in-flight FAL job.")
            status = self.http.get(status_url, params={"logs": "false"}, headers=auth, timeout=60.0).json()
            if status.get("status") == "COMPLETED":
                break
            time.sleep(_POLL_S)
        self.http.get(status_url, params={"logs": "false"}, headers=auth, timeout=60.0)
        return self.http.get(response_url, headers=auth, timeout=120.0).json()


def payload(meta: Mapping[str, Any], prompt: str, aspect: str, images: Sequence[str] | None = None,
            overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Defaults, the model's own size spelling and the overrides, kept to the model's whitelist
    (`prompt` and the source-image key always survive: every endpoint needs them)."""
    edit = images is not None
    supports = set(meta.get("edit_supports") or ()) if edit else set(meta["supports"])
    sizes = meta["sizes"]
    aspect = aspect if aspect in sizes else "landscape"
    body: dict[str, Any] = dict(meta.get("defaults") or {})
    body["prompt"] = prompt.strip()
    required = {"prompt"}
    if edit:
        key = meta.get("edit_image_param") or "image_urls"
        body[key] = list(images or ()) if key == "image_urls" else next(iter(images or ()), "")
        required.add(key)
    size_key = _SIZE_KEYS.get(meta["size_style"])
    if size_key is None and not edit:
        raise ValueError(f"Unknown size_style: {meta['size_style']!r}")
    if size_key is not None and (not edit or size_key in supports):
        body[size_key] = sizes[aspect]
    body.update({k: v for k, v in (overrides or {}).items() if v is not None})
    return {k: v for k, v in body.items() if k in supports or k in required}


def upscale_arguments(upscaler: Mapping[str, Any], image_url: str, prompt: str) -> dict[str, Any]:
    return {"image_url": image_url, "prompt": f"{upscaler['prompt']}, {prompt}", "upscale_factor": upscaler["factor"],
            "negative_prompt": upscaler["negative_prompt"], "creativity": upscaler["creativity"],
            "resemblance": upscaler["resemblance"], "guidance_scale": upscaler["guidance_scale"],
            "num_inference_steps": upscaler["steps"], "enable_safety_checker": upscaler["safety_checker"]}


def fit_inline(urls: list[str], packages: Provisioner, budget: int = INLINE_BUDGET) -> list[str]:
    """Downscale the inlined (`data:`) sources until together they fit the gateway's body budget."""
    inline = [u for u in urls if u.startswith("data:")]
    if sum(map(len, inline)) <= budget or not packages.available("vision"):
        return urls
    share = budget // len(inline)
    return [_shrink(u, share) if u.startswith("data:") and len(u) > share else u for u in urls]


def _shrink(url: str, budget: int) -> str:
    from PIL import Image, ImageOps

    try:
        img = Image.open(io.BytesIO(base64.b64decode(url.partition(",")[2])))
        img.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        return url
    img = ImageOps.exif_transpose(img)
    alpha = "A" in img.getbands() or "transparency" in img.info
    fmt, mime = ("PNG", "image/png") if alpha else ("JPEG", "image/jpeg")
    img = img.convert("RGBA") if alpha else img.convert("RGB")
    side = max(img.size)
    while True:
        frame = img.copy()
        frame.thumbnail((side, side))
        out = io.BytesIO()
        frame.save(out, fmt, quality=90)
        data = f"data:{mime};base64,{base64.b64encode(out.getvalue()).decode('ascii')}"
        if len(data) <= budget or side <= 256:
            return data
        side = int(side * 0.75)


def http_status(error: Exception) -> int | None:
    return error.status if isinstance(error, HttpError) else None
