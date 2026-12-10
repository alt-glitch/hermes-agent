"""Set the Hermes desktop app's accent colour, light/dark mode and layout, or show a picker card.

The renderer applies the values and answers with what it applied, so the model reports what the user
sees: an unknown layout preset, a session that is not on screen and an absent desktop window all come
back as errors. Swatch ids and preset ids are validated again in the renderer, which also knows the
user's own saved layouts.
"""

import json
import re
from typing import Callable, Optional

from tools.registry import tool_error

ACCENT_SWATCHES = ("mono", "green", "cyan", "nous", "violet", "pink", "red", "orange")
# The theme's own accent; the renderer stores it as "no accent pick".
THEME_ACCENT = "theme"
MODES = ("light", "dark", "system")
PICKERS = ("accent", "layout")
# The bundled presets (apps/desktop/src/app/contrib/layout-presets.ts). Simple mode shows only the
# first two; applying an Advanced preset switches the app to Advanced mode.
SIMPLE_LAYOUTS = ("sidebar-left", "sidebar-right")
ADVANCED_LAYOUTS = ("default", "basic", "focus", "terminal-deck", "quad")

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _accent_error(accent: str) -> Optional[str]:
    if accent in ACCENT_SWATCHES or accent == THEME_ACCENT or _HEX.match(accent):
        return None
    return json.dumps({"success": False, "error": f"Unknown accent {accent!r}: use a swatch id, 'theme' or #rrggbb.",
                       "available": [*ACCENT_SWATCHES, THEME_ACCENT]}, ensure_ascii=False)


def set_theme_tool(accent: Optional[str] = None, mode: Optional[str] = None, layout: Optional[str] = None,
                   picker: Optional[str] = None, callback: Optional[Callable[[dict], dict]] = None) -> str:
    """Apply the given appearance values, or show one picker card and wait for the pick."""
    if callback is None:
        return tool_error("set_theme is only available in the Hermes desktop app.")
    values = {key: value.strip() for key, value in (("accent", accent), ("mode", mode), ("layout", layout))
              if isinstance(value, str) and value.strip()}
    if picker is not None:
        if picker not in PICKERS:
            return tool_error(f"picker must be one of: {', '.join(PICKERS)}.")
        if values:
            return tool_error("picker shows a card for the user to choose; pass picker alone, without values.")
        return json.dumps(callback({"picker": picker}), ensure_ascii=False)
    if not values:
        return tool_error("Pass at least one of accent, mode or layout, or picker to let the user choose.")
    if "mode" in values and values["mode"] not in MODES:
        return json.dumps({"success": False, "error": f"Unknown mode {values['mode']!r}.", "available": list(MODES)},
                          ensure_ascii=False)
    if "accent" in values and (error := _accent_error(values["accent"])):
        return error
    return json.dumps(callback(values), ensure_ascii=False)
