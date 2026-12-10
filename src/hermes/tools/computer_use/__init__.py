"""computer_use: drive the desktop through cua-driver.

- `tool`: the handler (hard blocks, approval, dispatch, result shaping) and `release`.
- `_cua`: the cua-driver backend (target selection, capture, input, element tokens).
- `_mcp`: a Model Context Protocol client over a child's stdio.
"""
from __future__ import annotations

from hermes.tools.computer_use.tool import computer_use, release

__all__ = ["computer_use", "release"]
