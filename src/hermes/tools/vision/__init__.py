"""vision_analyze: an image from a URL, a file or a `data:` URL, described by the auxiliary vision model.

- `_source`: resolving the source to bytes (SSRF guard and blocklist per hop, size caps, the file
  tools' read refusals, magic-byte typing).
- `_image`: format normalization, region crop and downscale (Pillow, the optional `vision` package).
- `_tool`: the handler, the side-task model call and `main`'s error wording.
- `_native`: where the model sees pictures in a tool result, the image handed to it, sized for reuse.
- `routing`: the one gate for pictures, which the surface build asks: the root resolves its names on first use,
  so `import hermes.tools.vision.routing` loads no handler (`test_core_tools_surface.py`).
"""
from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from hermes.tools.vision._native import MAX_SIDE, embed, reserve
    from hermes.tools.vision._tool import analyze, side_model, vision_analyze

_LAZY = {"MAX_SIDE": "_native", "embed": "_native", "reserve": "_native", "analyze": "_tool",
         "side_model": "_tool", "vision_analyze": "_tool"}


def __getattr__(name: str) -> object:
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module 'hermes.tools.vision' has no attribute {name!r}")
    value = getattr(importlib.import_module(f"hermes.tools.vision.{module}"), name)
    globals()[name] = value
    return value


__all__ = ["MAX_SIDE", "analyze", "embed", "reserve", "side_model", "vision_analyze"]
