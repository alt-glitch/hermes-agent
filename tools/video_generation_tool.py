#!/usr/bin/env python3
"""``video_generate``: one tool dispatching to a plugin-registered :class:`VideoGenProvider`
(``agent/video_gen_provider.py`` ABC, ``agent/video_gen_registry.py``, ``plugins/video_gen/<name>/``).

Ships **no in-tree provider**: enable a plugin and select it in ``hermes tools`` → Video
Generation. The tool layer only does lightweight validation; each provider clamps/ignores
unsupported params inside ``generate``. Video edit/extend are deliberately not exposed here.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from agent.video_gen_provider import (
    COMMON_ASPECT_RATIOS,
    COMMON_RESOLUTIONS,
    DEFAULT_ASPECT_RATIO,
    DEFAULT_RESOLUTION,
    error_response)
from tools.registry import tool_error
from tools.video_generation_selection import (
    _provider_call, _read_configured_video_model, _read_configured_video_provider, _resolve_active_provider)

logger = logging.getLogger(__name__)


def _missing_provider_error(configured: Optional[str]) -> str:
    if configured:
        return json.dumps(error_response(
            error=(f"video_gen.provider='{configured}' is set but no plugin registered that name. "
                   f"Run `hermes plugins list` to see installed video gen backends, or "
                   f"`hermes tools` → Video Generation to pick one."),
            error_type="provider_not_registered", provider=configured))
    return json.dumps(error_response(
        error=("No video generation backend is configured. Run `hermes tools` → "
               "Video Generation to enable one (xAI, FAL, OpenRouter, or DeepInfra)."),
        error_type="no_provider_configured"))


_BOOL_WORDS = {"true": True, "1": True, "yes": True, "on": True,
               "false": False, "0": False, "no": False, "off": False}


def _coerce_int(value: Any) -> Optional[int]:
    try:
        return None if value is None or value == "" else int(value)
    except (TypeError, ValueError):
        return None


def _coerce_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    return _BOOL_WORDS.get(value.strip().lower()) if isinstance(value, str) else None


def _normalize_reference_images(value: Any) -> Optional[list[str]]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return None
    return [item.strip() for item in value if isinstance(item, str) and item.strip()] or None


def _handle_video_generate(args: dict[str, Any], **_kw: Any) -> str:
    prompt = (args.get("prompt") or "").strip()
    image_url = (args.get("image_url") or "").strip() or None
    reference_image_urls = _normalize_reference_images(args.get("reference_image_urls"))
    task_id = _kw.get("task_id")

    # Confinement chokepoint (mirrors image_generate): non-local backends hand providers data: URLs.
    from tools.image_generation_tool import _confine_source_images
    image_url, reference_image_urls, confine_error = _confine_source_images(
        image_url, reference_image_urls, task_id)
    if confine_error is not None:
        return confine_error
    # No video API reads our disk, so local paths become data: URLs (guarded read) for every
    # backend; only a provider declaring an inline body budget gets its sources downscaled.
    sources = ([image_url] if image_url else []) + (reference_image_urls or [])
    provider = _resolve_active_provider()
    if sources:
        from tools.image_generation_tool import _fit_inline_budget, _inline_local_sources
        try:
            inlined = _inline_local_sources(sources)
        except ValueError as exc:
            return tool_error(str(exc))
        budget = _provider_call(provider, "capabilities", {}).get("max_inline_image_chars")
        if budget:
            inlined = _fit_inline_budget(inlined, int(budget))
        if image_url:
            image_url, inlined = inlined[0], inlined[1:]
        reference_image_urls = inlined or None
    # Coerced BEFORE validation (ordering parity: a bad value raises before a missing prompt).
    optional = {
        "duration": _coerce_int(args.get("duration")),
        "aspect_ratio": (args.get("aspect_ratio") or DEFAULT_ASPECT_RATIO).strip() or DEFAULT_ASPECT_RATIO,
        "resolution": (args.get("resolution") or DEFAULT_RESOLUTION).strip() or DEFAULT_RESOLUTION,
        "negative_prompt": (args.get("negative_prompt") or "").strip() or None,
        "audio": _coerce_bool(args.get("audio")),
        "seed": _coerce_int(args.get("seed")),
        "upscale": _coerce_bool(args.get("upscale"))}

    # Soft validation — providers do their own; our surface never accepts image-only.
    if not prompt:
        return tool_error("prompt is required for video generation")
    if "operation" in args or "video_url" in args:
        return tool_error(
            "video_generate only supports text-to-video, image-to-video, and "
            "reference-to-video; use a provider-specific tool for video edit/extend")
    configured = _read_configured_video_provider()
    if provider is None:
        return _missing_provider_error(configured)

    # Config, then provider default; a ``model`` in args is ignored (models do not choose models).
    model = _read_configured_video_model() or provider.default_model()
    kwargs: dict[str, Any] = {
        "model": model, "image_url": image_url, "reference_image_urls": reference_image_urls, **optional}
    # Drop None entries so providers see clean defaults.
    kwargs = {k: v for k, v in kwargs.items() if v is not None}
    pname = getattr(provider, "name", "?")

    def _err(error: str, error_type: str) -> str:
        return json.dumps(error_response(
            error=error, error_type=error_type,
            provider=getattr(provider, "name", ""), model=model or "", prompt=prompt))
    try:
        result = provider.generate(prompt=prompt, **kwargs)
    except TypeError as exc:
        # An un-widened provider signature is a plugin bug, not a caller error.
        logger.warning("video_gen provider '%s' rejected kwargs (signature too narrow): %s", pname, exc)
        return _err(
            f"Provider '{pname}' signature is out of date with the video_generate schema. "
            f"Report this to the plugin author.",
            "provider_contract")
    except Exception as exc:
        logger.warning("video_gen provider '%s' raised: %s", pname, exc)
        return _err(f"Provider '{pname}' error: {exc}", "provider_exception")
    if not isinstance(result, dict):
        return _err("Provider returned a non-dict result", "provider_contract")
    return json.dumps(result)
