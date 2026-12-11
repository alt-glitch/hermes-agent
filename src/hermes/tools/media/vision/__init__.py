"""vision_analyze and video_analyze: an image or a video from a URL, a file or a `data:` URL, described by the
auxiliary vision model (or, where the model sees pictures itself, handed to it).

- `source`: resolving the source to bytes (SSRF guard and blocklist per hop, size caps, the file
  tools' read refusals, magic-byte typing).
- `pixels`: format normalization, region crop and downscale (Pillow, the optional `vision` package).
- `handler`: vision_analyze, the side-task model call and `main`'s error wording.
- `in_conversation`: where the model sees pictures in a tool result, the image handed to it, sized for reuse.
- `video`: video_analyze, the video sibling on the same side task, sources and URL policy.
- `routing`: the one gate for pictures, which the surface build asks without loading a handler.

The root holds no names: a caller imports the submodule it needs, so the surface build's `routing` loads no
handler (`test_core_tools_surface.py`).
"""

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ = ["handler", "in_conversation", "pixels", "routing", "source", "video"]
