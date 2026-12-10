"""Tool specs: image_generate, text_to_speech, video_generate. Schemas: ``media.json``."""

from tools.spec import ToolSpec, merge_overrides, words


def handle_text_to_speech(args, **kw):
    from tools.tts_tool import text_to_speech_tool

    return text_to_speech_tool(
        text=args.get("text", ""),
        **{k: args.get(k) for k in ("output_path", "speed", "instructions", "voice_id", "find_voices")},
    )


# Param snippets assembled per-capability by render_image_generate.
_IMAGE_URL_PARAM = {
    "type": "string",
    "description": (
        "Source image to edit/transform (image-to-image). A public URL or "
        "an absolute local file path from the conversation. Omit for "
        "text-to-image."
    ),
}

# Creative-control vocabulary (Krea 2 and Krea 3 today); a provider advertises the names it honors
# via ``capabilities()["creative_controls"]`` and only those reach the schema and its ``generate()``.
_CREATIVE_CONTROL_PARAMS = {
    "creativity": {
        "type": "string", "enum": ["raw", "low", "medium", "high"],
        "description": "Prompt expansion: raw (none), low, medium or high.",
    },
    "thinking": {
        "type": "string", "enum": ["fast", "high"],
        "description": "How much the model plans before generating: fast (default) or high for complex multi-step edits.",
    },
    "resolution": {
        "type": "string", "enum": ["1K", "2K"],
        "description": "Output size: 1K (default) or 2K when small text or fine detail matters.",
    },
    "intensity": {
        "type": "integer", "minimum": -100, "maximum": 100,
        "description": "Style intensity, -100 muted to 100 highly stylized. 0 neutral.",
    },
    "complexity": {
        "type": "integer", "minimum": -100, "maximum": 100,
        "description": "Composition density, -100 minimal to 100 dense. 0 neutral.",
    },
    "movement": {
        "type": "integer", "minimum": -100, "maximum": 100,
        "description": "Motion in the scene, -100 static to 100 dynamic. 0 neutral.",
    },
}

_STYLE_PROMPT_PARAM = {
    "type": "string",
    "description": (
        "The subject and scene to generate. Be detailed and descriptive; "
        "reference images supply only the look."
    ),
}

_STYLE_IMAGE_URL_PARAM = {
    "type": "string",
    "description": (
        "Style reference: its look is copied, the image itself is not edited. "
        "A public URL or an absolute local file path. Describe the subject in "
        "the prompt. Omit for text-to-image."
    ),
}

_UPSCALE_PARAM = {
    "type": "boolean",
    "description": (
        "Post-generation high-resolution pass (~2x, extra cost/latency), "
        "off by default. A creative enhancer that can alter fine detail "
        "(rendered text, faces) — use only when resolution matters more "
        "than fidelity."
    ),
}


def render_image_generate(fn, ctx=None):
    """Render description AND params from the active model's capabilities; args it cannot
    honor are NOT advertised (the handler still accepts them for replay compat)."""
    base_desc = (
        "{lead} {edit_clause}Use this rather than calling image APIs or scripts directly. "
        "Returns the result in the `image` field — a URL or an absolute "
        "file path; reference it in your response using the current "
        "platform's file-delivery convention."
    )
    from tools.image_generation_selection import _active_image_capabilities

    info = _active_image_capabilities()
    max_refs = int(info.get("max_reference_images") or 0)
    can_edit = "image" in set(info.get("modalities") or ["text"])
    static_props = fn["parameters"]["properties"]
    properties = {
        "prompt": static_props["prompt"], "aspect_ratio": static_props["aspect_ratio"]}
    style_refs = info.get("source_image_role") == "style"
    if can_edit:
        if style_refs:
            lead = "Generate images, optionally styled on reference images, via configured model."
            edit_clause = "Pass style references in image_url. "
            properties["prompt"] = _STYLE_PROMPT_PARAM
            properties["image_url"] = _STYLE_IMAGE_URL_PARAM
            refs_desc = "More style references. URLs or absolute local paths."
        else:
            lead = ("Generate or edit images (with reference images) using the configured model."
                    if max_refs > 1 else "Generate or edit images using the configured image model.")
            edit_clause = "Pass image_url to edit / transform an existing image. "
            properties["image_url"] = _IMAGE_URL_PARAM
            refs_desc = (
                "Additional reference images (style, "
                "character, or composition) guiding an edit. URLs or "
                "absolute local paths."
            )
        if max_refs > 1:
            properties["reference_image_urls"] = {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": max_refs,
                "description": refs_desc,
            }
    else:
        lead = "Generate images from text with the configured model (it cannot edit images)."
        edit_clause = ""
    if info.get("supports_upscale"):
        properties["upscale"] = _UPSCALE_PARAM
    for name in info.get("creative_controls") or []:
        if name in _CREATIVE_CONTROL_PARAMS:
            properties[name] = _CREATIVE_CONTROL_PARAMS[name]
    return {**fn, "description": base_desc.format(lead=lead, edit_clause=edit_clause),
            "parameters": {"type": "object", "properties": properties, "required": ["prompt"]}}


# video_generate's schema reflects the active backend's actual capabilities so the model usually
# gets the call right first try. Optional params below are advertised only when the provider's
# capabilities() sets the flag (order = schema property order).
_CAPABILITY_PARAMS = (
    ("supports_negative_prompt", "negative_prompt", {
        "type": "string",
        "description": "Content to avoid in the output.",
    }),
    ("supports_audio", "audio", {
        "type": "boolean",
        "description": "Enable native audio generation (affects pricing tier).",
    }),
    ("supports_seed", "seed", {
        "type": "integer",
        "description": "Seed for reproducible outputs.",
    }),
    ("supports_upscale", "upscale", {
        "type": "boolean",
        "description": (
            "High-resolution pass via the backend's video upscaler "
            "(~2x, extra cost/latency). Omit for native resolution."
        ),
    }),
)

_GENERIC_DESCRIPTION = (
    "Generate video from text, a still image or reference images (configured model). "
    "Pass `image_url` to animate an image or `reference_image_urls` for "
    "reference-to-video. Video edit/extend workflows are not part of this "
    "unified surface; use a dedicated provider-specific tool when one is "
    "available. The backend and model family are user-configured via "
    "`hermes tools` → Video Generation; the agent does not pick them. "
    "Long-running generations may take 30 seconds to several minutes — "
    "the call blocks until the video is ready. Returns the result in the "
    "`video` field — either an HTTP URL or an absolute file path; reference "
    "it in your response using the current platform's file-delivery convention."
)


def _schema(description, properties):
    return {
        "description": description,
        "parameters": {"type": "object", "properties": properties, "required": ["prompt"]}}


def render_video_generate(fn, ctx=None):
    """Description AND params from capabilities() + the model's catalog entry; enums and duration
    bounds tighten to the active model. Unadvertised args are still accepted (replay compat)."""
    from tools.video_generation_selection import _provider_call, _read_configured_video_model, _resolve_active_provider

    static_props = fn["parameters"]["properties"]
    parts = [_GENERIC_DESCRIPTION]
    configured_model = _read_configured_video_model()
    provider = _resolve_active_provider()
    if provider is None:
        parts.append(
            "\nNo video backend is available. Calls will return an error "
            "until the user picks one via `hermes tools` → Video Generation.")
        return {**fn, **_schema("\n".join(parts), {"prompt": static_props["prompt"]})}
    caps = _provider_call(provider, "capabilities", {})
    models = _provider_call(provider, "list_models", [])
    active_model = configured_model or provider.default_model()
    model_meta = next((m for m in models if isinstance(m, dict) and m.get("id") == active_model), {})

    # Model caveats surface only what differs from the backend's overall capabilities.
    # FAL's plugin uses the singular ``modality`` key for single-modality entries.
    model_modalities = set(model_meta.get("modalities") or [])
    modality = model_meta.get("modality")
    if modality:
        model_modalities.add(modality)
    if "image" in model_modalities and "text" not in model_modalities:
        parts.append(
            "- this model is image-to-video only — image_url is REQUIRED; "
            "text-only calls will be rejected")
    elif "text" in model_modalities and "image" not in model_modalities:
        parts.append("- this model is text-to-video only — image_url is not supported")
    effective_modalities = model_modalities or set(caps.get("modalities") or [])
    can_i2v = "image" in effective_modalities
    t2v = "text" in effective_modalities
    if can_i2v and not t2v:
        parts.append("- image-to-video only: image_url is REQUIRED")
    elif not can_i2v:
        parts.append("- text-to-video only (no image input)")
    parts.extend(f"- {note}" for note in caps.get("description_notes") or ())
    properties = {"prompt": static_props["prompt"]}
    if can_i2v:
        properties["image_url"] = {
            "type": "string",
            "description": (
                "Still image to animate (image-to-video): a public HTTPS URL "
                "or a local file path. Omit for text-to-video.")}
        max_refs = int(caps.get("max_reference_images") or 0)
        if max_refs > 0:
            properties["reference_image_urls"] = {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": max_refs,
                "description": (
                    "Reference images, as public HTTPS URLs "
                    "or local file paths (style or character refs).")}
    min_duration = model_meta.get("min_duration", caps.get("min_duration"))
    max_duration = model_meta.get("max_duration", caps.get("max_duration"))
    duration_param = dict(static_props["duration"])
    if min_duration and max_duration:
        duration_param["minimum"] = int(min_duration)
        duration_param["maximum"] = int(max_duration)
        duration_param["description"] = "Video duration in seconds. Omit for the provider default."
    properties["duration"] = duration_param

    # Tighten enums to the active backend's actual sets when declared.
    for key, caps_key in (("aspect_ratio", "aspect_ratios"), ("resolution", "resolutions")):
        param = dict(static_props[key])
        if caps.get(caps_key):
            param["enum"] = list(caps[caps_key])
        properties[key] = param
    for flag, key, param in _CAPABILITY_PARAMS:
        if caps.get(flag):
            properties[key] = param
    if caps.get("audio_always_on") and not caps.get("supports_audio"):
        parts.append(
            "- audio: native stereo audio is generated with every video "
            "(always on; no toggle) — describe the desired sound in the "
            "prompt")
    return {**fn, **_schema("\n".join(parts), properties)}


def specs(s):
    return (
        ToolSpec(
            name="image_generate",
            toolset="image_gen",
            schema=s["image_generate"],
            handler="tools.image_generation_tool:_handle_image_generate",
            available="tools.image_generation_selection:check_image_generation_requirements",
            render="tools.specs.media:render_image_generate",
            emoji="🎨",
            compat_args=words(
                "complexity creativity image_url intensity movement reference_image_urls resolution thinking upscale"
            ),
        ),
        ToolSpec(
            name="text_to_speech",
            toolset="tts",
            schema=s["text_to_speech"],
            handler="tools.specs.media:handle_text_to_speech",
            available="tools.tts_tool:check_tts_requirements",
            render=merge_overrides("tools.tts_tool:_tts_schema_overrides"),
            emoji="🔊",
            compat_args=words("find_voices voice_id"),
        ),
        ToolSpec(
            name="video_generate",
            toolset="video_gen",
            schema=s["video_generate"],
            handler="tools.video_generation_tool:_handle_video_generate",
            available="tools.video_generation_selection:check_video_generation_requirements",
            render="tools.specs.media:render_video_generate",
            emoji="🎬",
            compat_args=words("audio image_url negative_prompt operation reference_image_urls seed upscale video_url"),
        ),
    )
