"""image_generate: FAL (direct or through the Nous gateway) and the OpenAI, xAI, DeepInfra and Meta
image APIs, with the tool's schema rendered from the configured model's capabilities.

- `catalog.json`: the model table (FAL catalog, per-provider capabilities, render text), read by
  `hermes.tools.specs.image_capabilities` (which backend and model are in effect, what they can do, the render).
- `handler`: the handler and the FAL flow (payload, edit endpoint, upscale).
- `fal`: image payload building and inline budget. The queue transport is shared with video.
- `providers`: the other providers' HTTP calls and `main`'s uniform result shape.
"""

from hermes.tools.media.image.handler import image_generate, managed_gateway, sprite_image

__all__ = ["image_generate", "managed_gateway", "sprite_image"]
