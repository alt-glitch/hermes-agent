"""vision_analyze: an image from a URL, a file or a `data:` URL, described by the auxiliary vision model.

- `source`: resolving the source to bytes (SSRF guard and blocklist per hop, size caps, the file
  tools' read refusals, magic-byte typing).
- `pixels`: format normalization, region crop and downscale (Pillow, the optional `vision` package).
- `handler`: the handler, the side-task model call and `main`'s error wording.
- `in_conversation`: where the model sees pictures in a tool result, the image handed to it, sized for reuse.
- `video`: video_analyze, the video sibling on the same side task, sources and URL policy.
- `routing`: the one gate for pictures, which the surface build asks: the root resolves its names on first use,
  so `import hermes.tools.media.vision.routing` loads no handler (`test_core_tools_surface.py`).
"""

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.tools.media.vision.handler import analyze, side_model, vision_analyze
    from hermes.tools.media.vision.in_conversation import MAX_SIDE, embed, reserve
    from hermes.tools.media.vision.video import video_analyze

_LAZY = {"MAX_SIDE": "in_conversation", "embed": "in_conversation", "reserve": "in_conversation", "analyze": "handler",
         "side_model": "handler", "vision_analyze": "handler", "video_analyze": "video"}


def __getattr__(name: str) -> object:
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module 'hermes.tools.media.vision' has no attribute {name!r}")
    value = getattr(importlib.import_module(f"hermes.tools.media.vision.{module}"), name)
    globals()[name] = value
    return value


__all__ = ["MAX_SIDE", "analyze", "embed", "reserve", "side_model", "video_analyze", "vision_analyze"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["routing"]
