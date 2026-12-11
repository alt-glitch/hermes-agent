"""vision_analyze: an image from a URL, a file or a `data:` URL, described by the auxiliary vision model.

- `_source`: resolving the source to bytes (SSRF guard and blocklist per hop, size caps, the file
  tools' read refusals, magic-byte typing).
- `_image`: format normalization, region crop and downscale (Pillow, the optional `vision` package).
- `_tool`: the handler, the side-task model call and `main`'s error wording.
- `_native`: where the model sees pictures in a tool result, the image handed to it, sized for reuse.
"""

from hermes.tools.vision._native import MAX_SIDE, embed, reserve
from hermes.tools.vision._tool import analyze, side_model, vision_analyze

__all__ = ["MAX_SIDE", "analyze", "embed", "reserve", "side_model", "vision_analyze"]
