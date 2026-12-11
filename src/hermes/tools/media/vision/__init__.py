"""vision_analyze: an image from a URL, a file or a `data:` URL, described by the auxiliary vision model.

- `source`: resolving the source to bytes (SSRF guard and blocklist per hop, size caps, the file
  tools' read refusals, magic-byte typing).
- `pixels`: format normalization, region crop and downscale (Pillow, the optional `vision` package).
- `handler`: the handler, the side-task model call and `main`'s error wording.
"""

from hermes.tools.media.vision.handler import analyze, side_model, vision_analyze

__all__ = ["analyze", "side_model", "vision_analyze"]
