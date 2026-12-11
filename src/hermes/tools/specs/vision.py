"""vision_analyze, and its video sibling video_analyze (the `video` toolset)."""

from typing import Any

from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import availability

_M = "hermes.tools.specs.vision"
# The auto route's aggregators, tried after the main provider: OpenRouter, Nous Portal, DeepInfra.
_AGGREGATOR_KEYS = ("OPENROUTER_API_KEY", "DEEPINFRA_API_KEY")


def vision_available(ctx: SurfaceContext) -> bool:
    """An auxiliary vision client could resolve, or images ride back natively. The auxiliary route is
    tried in order (explicit endpoint, main provider, aggregators), from config and environment only;
    the provider table that would answer "can the main provider build a client" lives in the model
    layer, so a named main provider counts when its endpoint or `<PROVIDER>_API_KEY` is present. Nous
    Portal OAuth is not read."""
    return availability.native_tool_images(ctx) or aux_vision_available(ctx)


def aux_vision_available(ctx: SurfaceContext) -> bool:
    """The auxiliary `vision` route could resolve (video_analyze's whole gate: a video never rides back
    natively)."""
    aux = availability.section(ctx, "auxiliary").get("vision")
    if isinstance(aux, dict) and str(aux.get("base_url") or "").strip():
        return True
    provider = ctx.provider.strip().lower()
    if provider in ctx.plugin_providers:
        return True
    if provider not in ("", "auto", "moa"):
        model = availability.section(ctx, "model")
        key = provider.upper().replace("-", "_") + "_API_KEY"
        if str(model.get("base_url") or "").strip() or availability.env(ctx, key):
            return True
    return any(availability.env(ctx, name) for name in _AGGREGATOR_KEYS)


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("vision_analyze", "vision", s["vision_analyze"], handler="hermes.tools.media.vision.handler:vision_analyze",
                 available=f"{_M}:vision_available",
                 parallel_safe=True),
        ToolSpec("video_analyze", "video", s["video_analyze"], handler="hermes.tools.media.vision.video:video_analyze",
                 available=f"{_M}:aux_vision_available", parallel_safe=True),
    )
