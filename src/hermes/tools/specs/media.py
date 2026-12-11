"""image_generate, text_to_speech, and video generation (video_generate, xai_video_edit, xai_video_extend)."""

import copy
from typing import Any

from hermes.core.json import JsonMapping, JsonObject
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, availability

_M = "hermes.tools.specs.media"


# image_gen.provider -> credentials any one of which makes it callable
_IMAGE_KEYS = {"openai": ("OPENAI_API_KEY",), "xai": ("XAI_API_KEY",), "deepinfra": ("DEEPINFRA_API_KEY",),
               "meta-ai": ("MODEL_API_KEY", "META_API_KEY", "META_MODEL_API_KEY")}


def image_generation_available(ctx: SurfaceContext) -> bool:
    """FAL with `FAL_KEY` or a Nous login for the gateway; a named provider with its credential. Reads
    the environment and `auth.json` only (no SDK import, no network)."""
    from hermes.tools.specs.image_capabilities import Selection

    section = availability.section(ctx, "image_gen")
    provider = Selection.read(section).provider
    if provider in _IMAGE_KEYS:
        return any(availability.env(ctx, key) for key in _IMAGE_KEYS[provider]) or (
            provider == "xai" and _auth_token(ctx, "xai-oauth"))
    if provider not in (None, "fal", "nous"):
        return False
    return bool(availability.env(ctx, "FAL_KEY")) or _auth_token(ctx, "nous")  # the FAL gateway needs a Nous login


def _auth_token(ctx: SurfaceContext, provider: str) -> bool:
    from hermes.tools.net import logins

    return bool(logins.access_token(logins.login(availability.home_path(ctx), provider)))


def render_image_generate(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """Description and parameters from what the configured image model can do: edit arguments, the
    reference cap, upscale and creative controls appear only when that model honours them."""
    from hermes.tools.specs.image_capabilities import Selection, capabilities, render

    selection = Selection.read(availability.section(rctx.surface, "image_gen"))
    return render(fn, capabilities(selection, rctx.surface.environ))


def video_generation_available(ctx: SurfaceContext) -> bool:
    """A video backend this build has can be called: xAI with its login or `XAI_API_KEY`."""
    from hermes.tools.specs import video_capabilities as caps

    return caps.has_xai_credentials(ctx.environ, availability.home_path(ctx))


def xai_video_available(ctx: SurfaceContext) -> bool:
    """`video_gen.provider` is `xai` and xAI credentials are present (the edit and extend tools)."""
    from hermes.tools.specs import video_capabilities as caps

    return caps.Selection.read(ctx.config.data).provider == "xai" and video_generation_available(ctx)


def render_video_generate(fn: JsonMapping, rctx: RenderContext) -> JsonObject:
    """Description and parameters from what the active backend and its configured model can do."""
    from hermes.tools.specs import video_capabilities as caps

    surface = rctx.surface
    backend = caps.active(surface.config.data, surface.environ, availability.home_path(surface))
    return caps.render(fn, backend, caps.Selection.read(surface.config.data))


def tts_available(ctx: SurfaceContext) -> bool:
    """The configured TTS provider can speak now or after its first-use install; the same reading of config
    and environment synthesis uses (SPK-1). Plugin providers are not modelled and read as unavailable."""
    from hermes.tools.media.tts import ready

    return ready(availability.section(ctx, "tts"), ctx.config.user, ctx.environ, ctx.packages,
                 availability.lazy_installs_allowed(ctx))


_CONFIGURED_VOICE = ("Voice and provider are user-configured (built-in providers like edge/openai or custom command "
                     "providers under tts.providers.<name>), not model-selected.")
_ELEVENLABS_VOICE = ("The provider is user-configured (ElevenLabs); pick a voice per call with voice_id, found with "
                     "find_voices (one character per voice, e.g. for game NPCs).")


def _find_voices_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "description": (
            "Search voices instead of speaking (text is then not needed). Returns a page of voices with voice_id, "
            "labels, description and preview_url; pass next_page back as page. source 'library' (default) = the "
            "public Voice Library, thousands of community voices, most-used first, usable directly by voice_id; "
            "'account' = the user's own voices. The library search matches words in names and descriptions "
            "literally: when a role word ('dwarf', 'blacksmith') finds nothing, describe the sound instead "
            "('gravelly old', 'deep growl') with gender/age and use_case 'characters_animation'. You can't hear "
            "voices: choose from labels and description, and give the user preview_url links when the pick "
            "matters."),
        "properties": {
            "query": {"type": "string", "description": "Free-text search, e.g. 'orc' or 'gravelly old'."},
            "source": {"type": "string", "enum": ["library", "account"]},
            "gender": {"type": "string", "description": "e.g. male, female, neutral."},
            "age": {"type": "string", "description": "e.g. young, middle_aged, old."},
            "accent": {"type": "string", "description": "e.g. british, american, scottish."},
            "language": {"type": "string", "description": "ISO 639-1 code, e.g. en."},
            "use_case": {"type": "string",
                         "description": "Library only, e.g. characters_animation, narrative_story, conversational."},
            "sort": {"type": "string",
                     "enum": ["usage_character_count_1y", "trending", "cloned_by_count", "created_date"],
                     "description": "Library only; default usage_character_count_1y (most used)."},
            "page": {"type": "string", "description": "next_page from the previous result."},
            "page_size": {"type": "integer", "description": "1-100, default 20."},
        },
    }


def render_text_to_speech(fn: dict[str, Any], rctx: RenderContext) -> dict[str, Any]:
    """The `output_path` default names the active profile's home, never one fixed at import. With ElevenLabs
    configured the model may pick a voice per call: `voice_id` and `find_voices` join the parameters."""
    params = copy.deepcopy(fn["parameters"])
    params["properties"]["output_path"]["description"] = (
        "Optional custom file path to save the audio. Defaults to "
        f"{availability.display_home(rctx.surface)}/audio_cache/<timestamp>.mp3")
    from hermes.tools.media.tts import elevenlabs_voices

    if not elevenlabs_voices(availability.section(rctx.surface, "tts")):
        return {**fn, "parameters": params}
    params["properties"]["voice_id"] = {
        "type": "string",
        "description": "ElevenLabs voice for this audio (a voice_id from find_voices). Omit to use the user's "
                       "configured voice."}
    params["properties"]["find_voices"] = _find_voices_schema()
    params["required"] = []   # a find_voices call carries no text
    return {**fn, "description": fn["description"].replace(_CONFIGURED_VOICE, _ELEVENLABS_VOICE),
            "parameters": params}


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("image_generate", "image_gen", s["image_generate"], handler="hermes.tools.media.image:image_generate",
                 available=f"{_M}:image_generation_available", render=f"{_M}:render_image_generate",
                 parallel_safe=True),
        ToolSpec("text_to_speech", "tts", s["text_to_speech"], handler="hermes.tools.media.tts:text_to_speech",
                 available=f"{_M}:tts_available",
                 render=f"{_M}:render_text_to_speech"),
        ToolSpec("video_generate", "video_gen", s["video_generate"], handler="hermes.tools.media.video:video_generate",
                 available=f"{_M}:video_generation_available", render=f"{_M}:render_video_generate"),
        ToolSpec("xai_video_edit", "video_gen", s["xai_video_edit"], handler="hermes.tools.media.video:xai_video_edit",
                 available=f"{_M}:xai_video_available"),
        ToolSpec("xai_video_extend", "video_gen", s["xai_video_extend"],
                 handler="hermes.tools.media.video:xai_video_extend", available=f"{_M}:xai_video_available"),
    )
