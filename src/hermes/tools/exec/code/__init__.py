"""execute_code: Python scripts that call Hermes tools.

- `handler`: the handler and its approval request (`guard`); `code_execution.*` settings.
- `kernel`: the local session kernel (one child per conversation, a cell per call).
- `capacity`: per-profile idle and count limits, with running cells protected.
- `runner`: the programs shipped into the child: the kernel runner and the `hermes_tools` stubs.
- `calls`: a script's tool call: allow-list, budget, then `run_tool`.
- `remote_kernel`: one Python session per terminal environment, with an idle exit.
- `remote`: remote file transfer, tool calls and the foreground fallback.
- `output`: redaction before the cut, the head/tail cap and its spill file, recovery hints.
"""

from hermes.tools.exec.code.calls import SANDBOX_TOOLS, SURFACE_KEY

__all__ = ["SANDBOX_TOOLS", "SURFACE_KEY"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["handler"]
