"""Service families a plugin can provide a backend for, each chosen by name in its config key.

API 1 names the families; each family's protocol is defined when its owner opens the family to plugins
(the host refuses a `[[backend]]` whose family it cannot bind yet, with that reason).
"""

from __future__ import annotations

FAMILIES: dict[str, str] = {
    "web_search": "web.search_backend",
    "image": "image_gen.provider",
    "speech": "tts.provider",
    "memory": "memory.provider",
}
"""Family -> the config key that picks a backend by name."""
