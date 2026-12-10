"""image_generate, text_to_speech."""
from __future__ import annotations

import copy
from typing import Any

from hermes.tools.specs import RenderContext, _host
from hermes.tools.types import SurfaceContext, ToolSpec

_M = "hermes.tools.specs.media"
# provider -> (pm extra, credential the provider needs whatever is installed)
_SDK_ON_DEMAND = {"edge": ("edge-tts", None), "elevenlabs": ("tts-premium", "ELEVENLABS_API_KEY"),
                  "mistral": ("mistral", "MISTRAL_API_KEY")}
_KEYED_TTS = {"deepinfra": ("DEEPINFRA_API_KEY",), "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY")}


def image_generation_available(ctx: SurfaceContext) -> bool:
    """FAL with its SDK. The managed gateway and plugin image providers are not modelled."""
    return bool(_host.env(ctx, "FAL_KEY")) and _host.extra_available(ctx, "fal")


def _tts_provider(ctx: SurfaceContext) -> str:
    provider = str(_host.section(ctx, "tts").get("provider") or "edge").strip().lower()
    return "openai" if provider == "nous" else provider


def _ready_after_install(ctx: SurfaceContext, provider: str) -> bool:
    """The SDK is absent but synthesis may install it, the machine can get it, and the credential the
    install cannot conjure is present."""
    extra, key = _SDK_ON_DEMAND[provider]
    if key and not _host.env(ctx, key):
        return False
    return _host.extra_supported(ctx, extra) and _host.lazy_installs_allowed(ctx)


def tts_available(ctx: SurfaceContext) -> bool:
    """The configured TTS provider can run now or after its first-use install. Command providers
    (`tts.providers.<name>.command`) count; openai, minimax, xai, the local engines and plugin providers
    need checks this build lacks and read as unavailable."""
    provider = _tts_provider(ctx)
    providers = _host.section(ctx, "tts").get("providers")
    entry = providers.get(provider) if isinstance(providers, dict) else None
    if isinstance(entry, dict) and str(entry.get("command") or "").strip():
        return True
    if provider in _SDK_ON_DEMAND:
        extra, key = _SDK_ON_DEMAND[provider]
        installed = _host.extra_available(ctx, extra) and (not key or bool(_host.env(ctx, key)))
        return installed or _ready_after_install(ctx, provider)
    return any(_host.env(ctx, key) for key in _KEYED_TTS.get(provider, ()))


def render_text_to_speech(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """The `output_path` default names the active profile's home, never one fixed at import."""
    params = copy.deepcopy(fn["parameters"])
    params["properties"]["output_path"]["description"] = (
        "Optional custom file path to save the audio. Defaults to "
        f"{_host.display_home(rctx.surface)}/audio_cache/<timestamp>.mp3")
    return {**fn, "parameters": params}


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("image_generate", "image_gen", s["image_generate"], handler="hermes.tools.media.image:image_generate",
                 available=f"{_M}:image_generation_available",
                 parallel_safe=True),
        ToolSpec("text_to_speech", "tts", s["text_to_speech"], handler="hermes.tools.media.tts:text_to_speech",
                 available=f"{_M}:tts_available",
                 render=f"{_M}:render_text_to_speech"),
    )
