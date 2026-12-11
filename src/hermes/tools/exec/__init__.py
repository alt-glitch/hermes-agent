"""Command execution: where commands run, how a child is started and ended, the terminal and
process_manage tools.

- `policy`: `TerminalPolicy` (the `terminal.*` settings, parsed once), `BACKENDS` (one `BackendSpec`
  row per backend name), `isolated()` and `unavailable()`.
- `backends/`: one module per backend (`foreground`, `docker`, `ssh`, `singularity`, `modal`, `daytona`,
  `vercel`) behind the `Backend` protocol in `backends/_base`.
- `spawn`: the one spawn-and-kill primitive (own session, `ProcessId` handles, whole-tree kill).
- `child_env`: the allowlisted environment every child gets.
- `shell`: the wrapper that carries `cd` and exports between commands on every backend.
- `environment`: the conversation's backend, shell state and processes; teardown and notices.
- `processes`, `completion`: background processes and their once-only completion; `process_values`,
  `stop_process`, `follow_process` (output after an offset) and `send_to_process` (stdin): what a host shows and
  does (the values are `hermes.core.background`'s `Process`, `OutputChunk`, `Stdin`).
- `terminal`, `processes_tool`: the tool handlers. `output`, `hints`, `guards`: what the model
  sees of a command, the recovery hint, the foreground refusals.
- `foreground`: bounded helper runs for other tool families (ripgrep, git, node).
"""

from hermes.tools.exec.child_env import child_environ
from hermes.tools.exec.completion import (
    Notice,
    completions,
    expecting,
    follow_process,
    next_completion,
    process_values,
    send_to_process,
    stop_process,
)
from hermes.tools.exec.foreground import run_bounded, run_text
from hermes.tools.exec.policy import (
    BACKENDS,
    BackendSpec,
    PolicyError,
    TerminalPolicy,
    isolated,
    policy,
    unavailable,
)

__all__ = [
    "BACKENDS", "BackendSpec", "Notice", "PolicyError", "TerminalPolicy", "child_environ", "completions", "expecting",
    "follow_process", "isolated", "next_completion", "policy", "process_values", "run_bounded", "run_text",
    "send_to_process", "stop_process", "unavailable",
]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["backends", "code", "foreground", "processes_tool", "terminal"]
