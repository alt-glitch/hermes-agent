"""Tool specs: image_generate, text_to_speech, video_generate. Schemas: ``media.json``."""

from tools.spec import ToolSpec, merge_overrides, words


def handle_text_to_speech(args, **kw):
    from tools.tts_tool import text_to_speech_tool

    return text_to_speech_tool(
        text=args.get("text", ""),
        **{k: args.get(k) for k in ("output_path", "speed", "instructions", "voice_id", "find_voices")},
    )


def specs(s):
    return (
        ToolSpec(
            name="image_generate",
            toolset="image_gen",
            schema=s["image_generate"],
            handler="tools.image_generation_tool:_handle_image_generate",
            available="tools.image_generation_tool:check_image_generation_requirements",
            render=merge_overrides("tools.image_generation_tool:_build_dynamic_image_schema"),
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
            available="tools.video_generation_tool:check_video_generation_requirements",
            render=merge_overrides("tools.video_generation_tool:_build_dynamic_video_schema"),
            emoji="🎬",
            compat_args=words("audio image_url negative_prompt operation reference_image_urls seed upscale video_url"),
        ),
    )
