"""vision_analyze: an image from a URL, a file or a `data:` URL, described by the auxiliary vision model.

- `source`: resolving the source to bytes (SSRF guard and blocklist per hop, size caps, the file
  tools' read refusals, magic-byte typing).
- `pixels`: format normalization, region crop and downscale (Pillow, the optional `vision` package).
- `handler`: the handler, the side-task model call and `main`'s error wording.
- `in_conversation`: where the model sees pictures in a tool result, the image handed to it, sized for reuse.
"""

from hermes.tools.media.vision.handler import analyze, side_model, vision_analyze
from hermes.tools.media.vision.in_conversation import MAX_SIDE, embed, reserve
from hermes.tools.media.vision.video import video_analyze

__all__ = ["MAX_SIDE", "analyze", "embed", "pixels", "reserve", "side_model", "video_analyze", "vision_analyze"]
