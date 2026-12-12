"""Video generation: video_generate over the configured backend, and xAI's own edit and extend tools.

- `handler`: video_generate (source inlining, the backend chosen by config, `main`'s refusals).
- `fal`: FAL family options, direct or managed queue, and optional SeedVR upscale.
- `jobs`: OpenRouter and DeepInfra asynchronous jobs, polling and content download.
- `xai`: xAI Grok Imagine's videos API (submit, poll, result) and the xai_video_edit / xai_video_extend tools.
- `shapes`: the success, failure and refusal shapes every video tool answers with.

What the backend can do, and the schema rendered from it, is `hermes.tools.specs.video_capabilities` (light).
"""

from hermes.tools.media.video.handler import video_generate, video_generate_with
from hermes.tools.media.video.xai import xai_video_edit, xai_video_edit_with, xai_video_extend, xai_video_extend_with

__all__ = ["video_generate", "video_generate_with", "xai_video_edit", "xai_video_edit_with", "xai_video_extend",
           "xai_video_extend_with"]
