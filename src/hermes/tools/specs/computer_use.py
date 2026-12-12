"""computer_use."""

import sys
from collections.abc import Mapping
from pathlib import Path

from hermes.core.json import JsonObject
from hermes.tools import runtime
from hermes.tools.registry.types import SurfaceContext, ToolSpec
from hermes.tools.specs import availability

_STREAM_BACKENDS = frozenset({"docker", "ssh"})  # backends whose sandbox can host the screen


def computer_use_available(ctx: SurfaceContext) -> bool:
    """The selected `computer_use.backend` can run. The bundled `cua` driver needs a supported OS and a
    driver binary (`HERMES_CUA_DRIVER_CMD`, else the pm-installed one), or a terminal backend whose image
    carries the driver. Another backend name stays available so the call names the missing provider
    instead of the tool silently vanishing (plugin providers are not loaded here)."""
    backend = str(availability.section(ctx, "computer_use").get("backend") or "").strip() or "cua"
    if backend != "cua":
        return True
    if sys.platform not in ("darwin", "win32", "linux"):
        return False
    try:
        if runtime.cua_driver(Path(availability.home_path(ctx)), ctx.environ):
            return True
    except runtime.Missing:
        return False
    placement = str(availability.section(ctx, "bot_desktop").get("placement") or "auto").strip().lower()
    return placement != "gateway" and availability.terminal_backend(ctx) in _STREAM_BACKENDS


def specs(s: Mapping[str, JsonObject]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("computer_use", "computer_use", s["computer_use"],
                 handler="hermes.tools.desktop.computer_use:computer_use",
                 available=computer_use_available),
    )
