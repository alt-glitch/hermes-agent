"""execute_code: Python scripts that call Hermes tools.

- `execute`: the handler and its approval request (`guard`); `code_execution.*` settings.
- `_kernel`: the local session kernel (one child per conversation, a cell per call).
- `_runner`: the programs shipped into the child: the kernel runner and the `hermes_tools` stubs.
- `_calls`: a script's tool call: allow-list, budget, then `run_tool`.
- `_remote`: one-shot runs on backends without a local process handle, tool calls as files.
- `_output`: redaction before the cut, the head/tail cap and its spill file, recovery hints.
"""

from hermes.tools.code._calls import SANDBOX_TOOLS, SURFACE_KEY

__all__ = ["SANDBOX_TOOLS", "SURFACE_KEY"]
