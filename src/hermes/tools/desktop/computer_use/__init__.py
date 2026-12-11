"""computer_use: drive the desktop through cua-driver.

- `handler`: the handler (hard blocks, approval, dispatch, result shaping) and `release`.
- `driver_command`/`driver_environ`: which cua-driver runs and with what environment (for `hermes computer-use`).
- `cua`: the cua-driver backend (target selection, capture, input, element tokens).
- `driver_client`: a Model Context Protocol client over a child's stdio.
"""
from __future__ import annotations

from hermes.tools.desktop.computer_use.cua import DriverMissing, driver_command, driver_environ
from hermes.tools.desktop.computer_use.handler import computer_use, release

__all__ = ["DriverMissing", "computer_use", "driver_command", "driver_environ", "release"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["handler"]
