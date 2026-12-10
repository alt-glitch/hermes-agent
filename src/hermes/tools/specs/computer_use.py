"""computer_use."""
from __future__ import annotations

import sys
from typing import Any

from hermes.tools.specs import _host
from hermes.tools.types import SurfaceContext, ToolSpec

_M = "hermes.tools.specs.computer_use"
_STREAM_BACKENDS = frozenset({"docker", "ssh"})  # backends whose sandbox can host the screen


def computer_use_available(ctx: SurfaceContext) -> bool:
    """The selected `computer_use.backend` can run. The bundled `cua` driver needs a supported OS and a
    driver binary (`HERMES_CUA_DRIVER_CMD`, else the pm-installed one), or a terminal backend whose image
    carries the driver. Another backend name stays available so the call names the missing provider
    instead of the tool silently vanishing (plugin providers are not loaded here)."""
    backend = str(_host.section(ctx, "computer_use").get("backend") or "").strip() or "cua"
    if backend != "cua":
        return True
    if sys.platform not in ("darwin", "win32", "linux"):
        return False
    override = _host.env(ctx, "HERMES_CUA_DRIVER_CMD")
    if override:
        return _host.which(ctx, override) is not None
    if _host.runtime_binary(ctx, "cua-driver", "cua-driver") is not None:
        return True
    placement = str(_host.section(ctx, "bot_desktop").get("placement") or "auto").strip().lower()
    return placement != "gateway" and _host.terminal_backend(ctx) in _STREAM_BACKENDS


def specs(s: dict[str, Any]) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec("computer_use", "computer_use", s["computer_use"], handler="hermes.tools.computer_use:computer_use",
                 available=f"{_M}:computer_use_available"),
    )
