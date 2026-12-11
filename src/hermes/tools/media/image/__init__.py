"""image_generate: FAL (direct or through the Nous gateway) and the OpenAI, xAI, DeepInfra and Meta
image APIs, with the tool's schema rendered from the configured model's capabilities.

- `catalog.json`: the model table (FAL catalog, per-provider capabilities, render text), read by
  `hermes.tools.specs._image` (which backend and model are in effect, what they can do, the render).
- `_tool`: the handler and the FAL flow (payload, edit endpoint, upscale).
- `_fal`: the FAL queue API (submit, poll, result) and payload building.
- `_providers`: the other providers' HTTP calls and `main`'s uniform result shape.
"""

from hermes.tools.media.image._tool import image_generate

__all__ = ["image_generate"]
