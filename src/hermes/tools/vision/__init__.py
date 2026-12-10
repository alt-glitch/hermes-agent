"""vision_analyze: an image from a URL, a file or a `data:` URL, described by the auxiliary vision model.

- `_source`: resolving the source to bytes (SSRF guard and blocklist per hop, size caps, the file
  tools' read refusals, magic-byte typing).
- `_image`: format normalization, region crop and downscale (Pillow, the optional `vision` package).
- `_tool`: the handler, the side-task model call and `main`'s error wording.
"""

from hermes.tools.vision._tool import analyze, side_model, vision_analyze

__all__ = ["analyze", "side_model", "vision_analyze"]
