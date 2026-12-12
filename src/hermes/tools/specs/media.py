"""image_generate, text_to_speech, and video generation (video_generate, xai_video_edit, xai_video_extend)."""

import copy
import json
import time
from collections.abc import Mapping
from pathlib import Path

from hermes.core.json import JsonObject, as_object, as_str
from hermes.model import AuthStore, Route, RouteError, RouteRequest, resolve
from hermes.model.credentials import jwt_expiry
from hermes.tools import xai_access
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import RenderContext, availability
from hermes.tools.specs.image_capabilities import Selection, capabilities, render
from hermes.tools.specs.video_models import ROUTER_DEFAULT

_V = "hermes.tools.specs.video_capabilities"   # video_generate's backend, availability and render


# image_gen.provider -> credentials any one of which makes it callable
_IMAGE_KEYS = {"openai": ("OPENAI_API_KEY",), "krea": ("KREA_API_KEY",), "deepinfra": ("DEEPINFRA_API_KEY",),
               "meta-ai": ("MODEL_API_KEY", "META_API_KEY", "META_MODEL_API_KEY")}


def media_route(home: Path, environ: Mapping[str, str], provider: str = "openrouter") -> Route | None:
    """The model resolver owns credentials and pool selection. Surface construction never refreshes a login."""
    model = "gpt-image-2" if provider == "openai-codex" else ROUTER_DEFAULT
    try:
        route = resolve(RouteRequest(provider=provider, model=model), environ, auth=AuthStore.at(home).read())
    except (RouteError, ValueError, OSError):
        return None
    if provider == "openai-codex":
        expiry = jwt_expiry(route.api_key.reveal()) if route.api_key else None
        if expiry is not None and expiry < time.time():
            return None
    return route if route.api_key else None


def image_generation_available(ctx: SurfaceContext) -> bool:
    """FAL with `FAL_KEY` or a Nous login for the gateway; a named provider with its credential. Reads
    the environment and `auth.json` only (no SDK import, no network)."""
    section = availability.section(ctx, "image_gen")
    return image_provider_available(ctx, Selection.read(section).provider)


def image_provider_available(ctx: SurfaceContext, provider: str | None) -> bool:
    """Check a provider before selecting it, using the same credentials as the image tool."""
    if provider == "xai":
        return xai_access.present(ctx.environ, availability.home_path(ctx))
    if provider in ("openrouter", "openai-codex"):
        return media_route(Path(availability.home_path(ctx)), ctx.environ, provider) is not None
    if provider in _IMAGE_KEYS:
        return any(availability.env(ctx, key) for key in _IMAGE_KEYS[provider])
    if provider not in (None, "fal", "nous"):
        return False
    return bool(availability.env(ctx, "FAL_KEY")) or login_present(Path(availability.home_path(ctx)), "nous")


def login_present(home: Path, provider: str) -> bool:
    try:
        store = json.loads((home / "auth.json").read_text(encoding="utf-8-sig"))
        state = store["providers"][provider]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    tokens = state.get("tokens") if isinstance(state, dict) and isinstance(state.get("tokens"), dict) else state
    return isinstance(tokens, dict) and bool(str(tokens.get("access_token") or "").strip())


def render_image_generate(fn: JsonObject, rctx: RenderContext) -> JsonObject:
    """Description and parameters from what the configured image model can do: edit arguments, the
    reference cap, upscale and creative controls appear only when that model honours them."""
    selection = Selection.read(availability.section(rctx.surface, "image_gen"))
    return render(fn, capabilities(selection, rctx.surface.environ))


def tts_available(ctx: SurfaceContext) -> bool:
    """The configured TTS provider can speak now or after its first-use install; the same reading of config
    and environment synthesis uses (SPK-1). Plugin providers are not modelled and read as unavailable."""
    from hermes.tools.media.tts import ready

    tts = availability.section(ctx, "tts")
    if str(tts.get("provider") or "").strip().lower() == "xai":
        return xai_access.present(ctx.environ, availability.home_path(ctx))
    return ready(tts, ctx.config.user, ctx.environ, ctx.packages,
                 availability.lazy_installs_allowed(ctx))


_CONFIGURED_VOICE = ("Voice and provider are user-configured (built-in providers like edge/openai or custom command "
                     "providers under tts.providers.<name>), not model-selected.")
_ELEVENLABS_VOICE = ("The provider is user-configured (ElevenLabs); pick a voice per call with voice_id, found with "
                     "find_voices (one character per voice, e.g. for game NPCs).")


def _find_voices_schema() -> JsonObject:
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


def render_text_to_speech(fn: JsonObject, rctx: RenderContext) -> JsonObject:
    """The `output_path` default names the active profile's home, never one fixed at import. With ElevenLabs
    configured the model may pick a voice per call: `voice_id` and `find_voices` join the parameters."""
    params = copy.deepcopy(as_object(fn.get("parameters")) or {})
    props = as_object(params.get("properties")) or {}
    output = as_object(props.get("output_path")) or {}
    output["description"] = (
        "Optional custom file path to save the audio. Defaults to "
        f"{availability.display_home(rctx.surface)}/audio_cache/<timestamp>.mp3")
    from hermes.tools.media.tts import elevenlabs_voices

    if not elevenlabs_voices(availability.section(rctx.surface, "tts")):
        return {**fn, "parameters": params}
    props["voice_id"] = {
        "type": "string",
        "description": "ElevenLabs voice for this audio (a voice_id from find_voices). Omit to use the user's "
                       "configured voice."}
    props["find_voices"] = _find_voices_schema()
    params["required"] = []   # a find_voices call carries no text
    description = (as_str(fn.get("description")) or "").replace(_CONFIGURED_VOICE, _ELEVENLABS_VOICE)
    return {**fn, "description": description, "parameters": params}


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("image_generate", "image_gen", s["image_generate"], handler="hermes.tools.media.image:image_generate",
                 available=image_generation_available, render=render_image_generate,
                 parallel_safe=True),
        ToolSpec("text_to_speech", "tts", s["text_to_speech"], handler="hermes.tools.media.tts:text_to_speech",
                 available=tts_available,
                 render=render_text_to_speech),
        ToolSpec("video_generate", "video_gen", s["video_generate"], handler="hermes.tools.media.video:video_generate",
                 available=f"{_V}:generation_available", render=f"{_V}:render_schema"),
        ToolSpec("xai_video_edit", "video_gen", s["xai_video_edit"], handler="hermes.tools.media.video:xai_video_edit",
                 available=f"{_V}:xai_tools_available"),
        ToolSpec("xai_video_extend", "video_gen", s["xai_video_extend"],
                 handler="hermes.tools.media.video:xai_video_extend", available=f"{_V}:xai_tools_available"),
    )
