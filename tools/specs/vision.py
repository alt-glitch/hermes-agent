"""Tool specs: vision_analyze, video_analyze. Schemas: ``vision.json``."""

from tools.spec import ToolSpec, words


def specs(s):
    return (
        ToolSpec(
            name="vision_analyze",
            toolset="vision",
            schema=s["vision_analyze"],
            handler="tools.vision_tools:_handle_vision_analyze",
            available="tools.vision_tools:check_vision_requirements",
            is_async=True,
            emoji="👁️",
            self_checked_args=words("question"),
        ),
        ToolSpec(
            name="video_analyze",
            toolset="video",
            schema=s["video_analyze"],
            handler="tools.vision_tools:_handle_video_analyze",
            available="tools.vision_tools:check_video_requirements",
            is_async=True,
            emoji="🎬",
            self_checked_args=words("question"),
        ),
    )
