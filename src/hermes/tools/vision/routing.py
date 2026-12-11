"""Where pictures go: one predicate for the user's attached images and one for every tool that captures a
picture (vision_analyze's native path, browser and computer_use screenshots, MCP images), as `main`'s
`decide_image_input_mode` and `_native_tool_result_images` are one gate whatever produced the image.

The agent asks these per turn; the surface build asks the same question, because two tool descriptions
change with the answer (browser_exec's vision paragraph, vision_analyze's native wording).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

ImageMode = Literal["native", "text"]


def image_mode(config: Mapping[str, object], provider: str, model: str, requested: str = "") -> ImageMode:
    """`agent.image_input_mode`: `native` and `text` are absolute; `auto` sends text when the user named an
    `auxiliary.vision` backend, else pictures to a model known to see them."""
    from hermes.model import supports_vision

    agent = config.get("agent")
    raw = agent.get("image_input_mode") if isinstance(agent, Mapping) else None
    mode = raw.strip().lower() if isinstance(raw, str) else ""
    if mode == "native" or mode == "text":
        return mode
    if _explicit_vision_backend(config):
        return "text"
    return "native" if supports_vision(provider, model, config, requested=requested) else "text"


def pictures_in_results(config: Mapping[str, object], provider: str, model: str, requested: str = "") -> bool:
    """Whether a tool hands this route the pictures it captures: images go to the model natively, and the
    route takes them inside a tool result (known to, or a model known to see, unless it refuses list-type
    tool content)."""
    from hermes.model import supports_vision, tool_result_images

    if image_mode(config, provider, model, requested) != "native":
        return False
    carries = tool_result_images(provider, model)
    return carries is True or (carries is None and supports_vision(provider, model, config,
                                                                   requested=requested) is True)


def _explicit_vision_backend(config: Mapping[str, object]) -> bool:
    auxiliary = config.get("auxiliary")
    vision = auxiliary.get("vision") if isinstance(auxiliary, Mapping) else None
    if not isinstance(vision, Mapping) or not vision:
        return False
    return not (str(vision.get("provider") or "").strip().lower() in ("", "auto")
                and not str(vision.get("model") or "").strip() and not str(vision.get("base_url") or "").strip())
