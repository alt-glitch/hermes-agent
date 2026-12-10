"""computer_use: drive the desktop through cua-driver.

- `tool`: the handler (hard blocks, approval, dispatch, result shaping) and `release`.
- `driver_command`/`driver_environ`: which cua-driver runs and with what environment (for `hermes computer-use`).
- `_cua`: the cua-driver backend (target selection, capture, input, element tokens).
- `_mcp`: a Model Context Protocol client over a child's stdio.
"""
from __future__ import annotations

from hermes.tools.computer_use._cua import DriverMissing, driver_command, driver_environ
from hermes.tools.computer_use.tool import computer_use, release

__all__ = ["DriverMissing", "computer_use", "driver_command", "driver_environ", "release"]
